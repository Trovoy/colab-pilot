import asyncio
from datetime import UTC, datetime, timedelta
from threading import Event
from uuid import uuid4

import pytest
import requests

from billing import affordable_seconds
from colab_attempt import retry_seconds, simulation
from models import Gpu, Policy
from runtime import VRAM, complete, reserve, tick
from scheduler import Allocation, Result, TaskState, attempt
from storage import now
from test_contract import check
from test_integrations import authorize, fake_google, live_client
from test_runtime import TASK, client, send

CHECK = "/api/v1/scheduler/preflight"
BODY = {"account_id": "mock"}


def test_preflight(tmp_path):
    with client(tmp_path) as c:
        send(c, "/api/v1/settings", {"reserve_cu": 995}, method="PUT")
        report = send(c, CHECK, BODY)
        check({"$ref": "#/components/schemas/Preflight"}, report)
        assert report["allowed"] and report["budget_cu"] == 5
        assert [g["gpu"] for g in report["candidates"]] == ["G4", "H100", "A100"]
        assert report["candidates"][2]["min_vram_mib"] == 80000
        assert report["candidates"][0]["affordable_seconds"] == 1800
        assert report["candidates"][0]["projected_cu"] == 5
        assert c.get(TASK).json()["total"] == 0
        assert send(c, CHECK, dict(BODY, policy={"max_cu_per_hour": 9}))[
            "blockers"
        ] == ["rate_exceeded"]
        task = send(c, TASK, BODY)
        assert not send(c, CHECK, BODY)["allowed"]
        asyncio.run(tick(c.app.state.db, None))
        session = c.get("/api/v1/dashboard").json()["session"]
        assert (
            abs(
                (
                    datetime.fromisoformat(session["stop_at"])
                    - datetime.fromisoformat(session["started_at"])
                ).total_seconds()
                - 1800
            )
            < 1
        )
        records = c.get(TASK + "/" + task["id"] + "/attempts").json()
        check({"$ref": "#/components/schemas/AttemptRecordPage"}, records)
        assert records["total"] == 1 and records["items"][0]["allocated_gpu"] == "G4"
        assert "endpoint" not in str(records)


def test_external_preflight(tmp_path, monkeypatch):
    seen = fake_google(monkeypatch)
    with live_client(tmp_path, monkeypatch) as c:
        id = authorize(c)
        send(c, "/api/v1/settings", {"reserve_cu": 70}, method="PUT")
        report = send(c, CHECK, {"account_id": id})
        assert not report["allowed"]
        assert {"conflict", "unsupported", "rate_unknown", "low_balance"} == set(
            report["blockers"]
        )
        assert all(g["projected_cu"] is None for g in report["candidates"])
        send(c, TASK, {"account_id": id}, status=501)
        assert len(seen) == 3


def test_cooldown_restart(tmp_path, monkeypatch):
    seen = fake_google(monkeypatch, 429)
    with live_client(tmp_path, monkeypatch) as c:
        authorize(c)
        assert c.get("/api/v1/accounts").status_code == 429
    with live_client(tmp_path, monkeypatch) as c:
        assert c.get("/api/v1/accounts").status_code == 429
        assert len(seen) == 2


def offline_error(status):
    provider = simulation(uuid4().hex, VRAM)
    transport = provider.api.session
    original = transport.request
    posts = []

    def respond(method, url, **kwargs):
        response = original(method, url, **kwargs)
        if method == "POST":
            posts.append(url)
            if status == "timeout":
                raise requests.ReadTimeout()
            response.status_code = status
            response.headers["Retry-After"] = "600"
        return response

    transport.request = respond
    return provider, posts


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, "auth_expired"),
        (403, "permission_denied"),
        (412, "quota_exceeded"),
        (429, "rate_limited"),
        (503, "allocation_uncertain"),
        ("timeout", "allocation_uncertain"),
    ],
)
def test_cli_status(status, error):
    provider, posts = offline_error(status)
    result = asyncio.run(attempt(provider, Policy(), 0, 7200))
    assert result.error == error and len(posts) == 1
    if error == "allocation_uncertain":
        assert result.state == "reconciling" and len(result.observed) == 1
    if status == 429:
        assert result.delay == 600
    asyncio.run(attempt(provider, Policy(), 0, 7200))
    assert len(posts) == 1


def test_unknown_outcome_persists(tmp_path):
    with client(tmp_path) as c:
        task = send(c, TASK, BODY)
        provider, posts = offline_error("timeout")
        asyncio.run(tick(c.app.state.db, provider))
    with client(tmp_path) as c:
        asyncio.run(tick(c.app.state.db, None))
        row = c.get(TASK + "/" + task["id"] + "/attempts").json()["items"][0]
        assert row["observed_count"] == 1 and row["status"] == "reconciling"
        assert c.get("/api/v1/sessions").json()["total"] == 0
        send(c, TASK, BODY, status=409)
        assert len(posts) == 1


def test_cancel_cannot_bypass_throttle(tmp_path):
    with client(tmp_path) as c:
        task = send(c, TASK, dict(BODY, policy={"max_wait_seconds": 30}))
        provider, _ = offline_error(429)
        asyncio.run(tick(c.app.state.db, provider))
        send(c, TASK + "/" + task["id"] + "/cancel")
    with client(tmp_path) as c:
        assert send(c, CHECK, BODY)["retry_at"]
        assert send(c, TASK, BODY, status=429)["code"] == "rate_limited"


def test_expiry_during_handshake():
    provider = simulation(uuid4().hex, VRAM)
    original = provider.api.session.request
    gate = Event()
    calls = []

    def delayed(method, url, **kwargs):
        calls.append(method)
        if "/assign?" in url and method == "GET":
            gate.wait(1)
        return original(method, url, **kwargs)

    provider.api.session.request = delayed

    async def run():
        try:
            result = await attempt(provider, Policy(), 0, 0.05)
            assert result.state == "reconciling"
        finally:
            gate.set()

    asyncio.run(run())
    assert "POST" not in calls


def test_late_success_keeps_slot(tmp_path):
    with client(tmp_path) as c:
        send(c, TASK, BODY)
        db = c.app.state.db
        task = reserve(db)
        task.deadline = now() - timedelta(seconds=2)
        complete(
            db,
            task,
            Result(TaskState.SUCCEEDED, allocation=Allocation("late", Gpu.G4, 95000)),
        )
        assert c.get(TASK).json()["items"][0]["status"] == "reconciling"
        send(c, TASK, BODY, status=409)


def test_numeric_edges():
    assert affordable_seconds(0.1, 10) == 36
    assert affordable_seconds(10, None) is None
    assert (
        retry_seconds(
            "Sun, 20 Dec 2026 01:00:00 GMT", datetime(2026, 12, 20, tzinfo=UTC)
        )
        == 3600
    )
    assert retry_seconds("invalid") is None
