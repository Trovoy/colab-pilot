import asyncio
import json
import logging
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
import requests
from colab_cli import client

from colab_attempt import SingleAttempt, classify, classify_outcome
from models import ErrorCode, Gpu
from scheduler import Rejected


class _FakeAssignTransport:
    def __init__(
        self, post_status=200, post_body=None, post_exc=None, post_headers=None
    ):
        self.post_status = post_status
        self.post_body = post_body
        self.post_exc = post_exc
        self.post_headers = post_headers or {}

    def request(self, method, url, **kwargs):
        parsed = urlsplit(url)
        params = parse_qs(parsed.query)
        gpu = params["accelerator"][0]
        if method == "GET":
            response = requests.Response()
            response.status_code = 200
            response.request = requests.Request(method, url).prepare()
            response._content = json.dumps(
                {
                    "nbh": params["nbh"][0],
                    "token": "secret-xsrf-token-value",
                    "acc": gpu,
                    "variant": "GPU",
                }
            ).encode()
            return response
        if self.post_exc is not None:
            raise self.post_exc
        response = requests.Response()
        response.status_code = self.post_status
        response.reason = "Error" if self.post_status >= 400 else "OK"
        response.headers.update(self.post_headers)
        response.request = requests.Request(method, url).prepare()
        body = (
            self.post_body
            if isinstance(self.post_body, str)
            else json.dumps(self.post_body)
        )
        response._content = body.encode()
        return response


def _attempt(transport):
    silent = logging.Logger("pilot.test.silent")
    silent.disabled = True
    api = client.Client(client.Prod(), transport, logger=silent)
    return SingleAttempt(api, uuid4().hex, {})


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (')]}\'\n{"outcome": 1}', ErrorCode.CAPACITY_EXHAUSTED),
        ({"outcome": "QUOTA_DENIED_REQUESTED_VARIANTS"}, ErrorCode.CAPACITY_EXHAUSTED),
        ({"outcome": 2}, ErrorCode.QUOTA_EXCEEDED),
        ({"outcome": "QUOTA_EXCEEDED_USAGE_TIME"}, ErrorCode.QUOTA_EXCEEDED),
        ({"outcome": 5}, ErrorCode.PERMISSION_DENIED),
        ({"outcome": "DENYLISTED"}, ErrorCode.PERMISSION_DENIED),
    ],
)
def test_http_200_explicit_outcome_maps_to_rejected(body, expected, caplog):
    attempt = _attempt(_FakeAssignTransport(post_status=200, post_body=body))
    with caplog.at_level(logging.WARNING, logger="colab_attempt"):
        with pytest.raises(Rejected) as exc:
            asyncio.run(attempt.allocate(Gpu.G4))
    assert exc.value.code == expected
    assert any(expected.value in rec.message for rec in caplog.records)
    assert all("secret-xsrf-token-value" not in rec.message for rec in caplog.records)


@pytest.mark.parametrize(
    "body",
    [
        {"outcome": 0},
        {"outcome": 4},
        {"outcome": True},
        {"outcome": 1.0},
        {"outcome": [1]},
        {"outcome": {"nested": 1}},
        {"outcome": "secret-credential-in-outcome"},
        {"outcome": 1, "endpoint": ""},
        {"outcome": 1, "endpoint": "m-s-already-allocated"},
        {
            "accelerator": {"outcome": 1},
            "endpoint": "m-s-already-allocated",
            "variant": 1,
            "runtimeProxyInfo": {
                "url": "https://example.invalid",
                "token": "super-secret-proxy-token",
                "tokenExpiresInSeconds": 60,
            },
        },
        {
            "accelerator": "G4",
            "endpoint": "m-s-already-allocated",
            "variant": 1,
            "runtimeProxyInfo": {"token": "super-secret-proxy-token"},
        },
    ],
)
def test_ambiguous_http_200_payload_still_reconciles(body, caplog):
    attempt = _attempt(_FakeAssignTransport(post_status=200, post_body=body))
    with caplog.at_level(logging.WARNING, logger="colab_attempt"):
        with pytest.raises(OSError):
            asyncio.run(attempt.allocate(Gpu.G4))
    assert any("-> reconciling" in rec.message for rec in caplog.records)
    assert all("super-secret-proxy-token" not in rec.message for rec in caplog.records)
    assert all(
        "secret-credential-in-outcome" not in rec.message for rec in caplog.records
    )


@pytest.mark.parametrize("status", [502, 503, 504])
def test_gateway_error_without_outcome_still_reconciles(status, caplog):
    attempt = _attempt(
        _FakeAssignTransport(post_status=status, post_body="<html>timeout</html>")
    )
    with caplog.at_level(logging.WARNING, logger="colab_attempt"):
        with pytest.raises(OSError):
            asyncio.run(attempt.allocate(Gpu.H100))
    assert any(
        f"status={status}" in rec.message and "-> reconciling" in rec.message
        for rec in caplog.records
    )


def test_http_503_with_outcome_still_reconciles_and_400_maps_cleanly():
    attempt = _attempt(
        _FakeAssignTransport(post_status=503, post_body=')]}\'\n{"outcome": 1}')
    )
    with pytest.raises(OSError):
        asyncio.run(attempt.allocate(Gpu.A100))
    assert attempt.reconcile_error == ErrorCode.PROVIDER_UNAVAILABLE

    denied = _attempt(
        _FakeAssignTransport(post_status=400, post_body=')]}\'\n{"outcome": 5}')
    )
    with pytest.raises(Rejected) as exc:
        asyncio.run(denied.allocate(Gpu.A100))
    assert exc.value.code == ErrorCode.PERMISSION_DENIED


def test_classify_outcome_guards_types_and_endpoint(caplog):
    assert classify_outcome({"outcome": True}) is None
    assert classify_outcome({"outcome": 1.0}) is None
    assert classify_outcome({"outcome": [1]}) is None
    assert classify_outcome({"outcome": {"nested": 1}}) is None
    assert classify_outcome({"outcome": 1, "endpoint": ""}) is None
    assert classify_outcome({"outcome": 1, "endpoint": "m-s-1"}) is None
    assert classify_outcome(None) is None

    response = requests.Response()
    response.status_code = 503
    exc = client.ColabRequestError(
        "boom", request=None, response=response, response_body="not-json"
    )
    assert isinstance(classify(exc, submitted=True), OSError)
    assert classify(exc, submitted=False).code == ErrorCode.PROVIDER_UNAVAILABLE

    empty_ep = client.ColabRequestError(
        "boom",
        request=None,
        response=response,
        response_body='{"outcome": 1, "endpoint": ""}',
    )
    assert isinstance(classify(empty_ep, submitted=True), OSError)

    attempt = _attempt(
        _FakeAssignTransport(
            post_status=503, post_body={"outcome": "secret-credential-in-503"}
        )
    )
    with caplog.at_level(logging.WARNING, logger="colab_attempt"):
        with pytest.raises(OSError):
            asyncio.run(attempt.allocate(Gpu.H100))
    assert any("outcome=UNKNOWN" in rec.message for rec in caplog.records)
    assert all("secret-credential-in-503" not in rec.message for rec in caplog.records)


def test_live_capacity_exhausted_skips_reconciling_and_populates_heatmap(
    tmp_path, monkeypatch
):
    from pydantic import TypeAdapter

    import colab_runtime as cr
    from test_colab_live import (
        TASK,
        authorize,
        fake_live_google,
        live_alloc_client,
        send,
    )

    fake_live_google(monkeypatch)

    def denied_post(*args, **kwargs):
        TypeAdapter(client.PostAssignmentResponse).validate_python({"outcome": 1})

    monkeypatch.setattr(cr.client.Client, "_post_assignment", denied_post)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            task = store.active(cr.Task)
            assert task.status == "waiting"
            assert task.error == "capacity_exhausted"
            assert task.next_attempt_at is not None
        heatmap = c.get(
            "/api/v1/analytics?group_by=weekday_hour&metric=attempts&limit=168"
        ).json()
        assert sum(item["requests"] for item in heatmap["items"]) == 1


def test_deeply_nested_json_error_body_falls_back_safely(monkeypatch):
    from types import SimpleNamespace

    import colab_attempt

    def boom(_text):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(colab_attempt, "json", SimpleNamespace(loads=boom))

    attempt_429 = _attempt(
        _FakeAssignTransport(
            post_status=429,
            post_body="{}",
            post_headers={"Retry-After": "600"},
        )
    )
    with pytest.raises(Rejected) as exc:
        asyncio.run(attempt_429.allocate(Gpu.G4))
    assert exc.value.code == ErrorCode.RATE_LIMITED
    assert exc.value.retry_after == 600

    attempt_503 = _attempt(_FakeAssignTransport(post_status=503, post_body="{}"))
    with pytest.raises(OSError):
        asyncio.run(attempt_503.allocate(Gpu.G4))


def test_live_http_503_reconciles_to_provider_unavailable(tmp_path, monkeypatch):
    from datetime import timedelta

    import colab_runtime as cr
    from storage import now
    from test_colab_live import (
        TASK,
        authorize,
        fake_live_google,
        live_alloc_client,
        send,
    )

    state = fake_live_google(monkeypatch)

    def gateway_503(*args, **kwargs):
        resp = requests.Response()
        resp.status_code = 503
        resp.reason = "Service Unavailable"
        raise client.ColabRequestError(
            "503", request=None, response=resp, response_body="<html>503</html>"
        )

    monkeypatch.setattr(cr.client.Client, "_post_assignment", gateway_503)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            task = store.active(cr.Task)
            assert task.status == "reconciling"
            assert task.error == "allocation_uncertain"
            assert len(store.all(cr.ReconcileHint)) == 1
            task.next_attempt_at = now()
            store.save(task, True)
            record = store.all(cr.AttemptRecord)[0]
            record.finished_at -= timedelta(seconds=61)
            store.save(record)
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            task = store.active(cr.Task)
            assert task.status == "waiting"
            assert task.error == "provider_unavailable"
            assert task.next_attempt_at > now()
            assert store.all(cr.ReconcileHint) == []
        heatmap = c.get(
            "/api/v1/analytics?group_by=weekday_hour&metric=attempts&limit=168"
        ).json()
        assert sum(item["requests"] for item in heatmap["items"]) == 1
        # A hardware-verification failure (failed + provider_unavailable) must NOT be counted.
        with runtime.db.transaction(True) as store:
            store.save(
                cr.AttemptRecord(
                    id="hw-verify-failed-attempt",
                    task_id=task.id,
                    number=99,
                    gpu="A100",
                    allocated_gpu="A100",
                    status="failed",
                    error="provider_unavailable",
                    started_at=now() - timedelta(minutes=2),
                    finished_at=now() - timedelta(minutes=1),
                )
            )
        heatmap_after = c.get(
            "/api/v1/analytics?group_by=weekday_hour&metric=attempts&limit=168"
        ).json()
        assert sum(item["requests"] for item in heatmap_after["items"]) == 1
        assert not state["assigned"]
