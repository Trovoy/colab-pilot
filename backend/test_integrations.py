import asyncio
import json
from datetime import timedelta
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from aiogram.types import Update
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from google.oauth2.credentials import Credentials

import google_access as ga
from main import create_app
from storage import now
from test_runtime import TASK, TOKEN, client, send, tick


def live_client(tmp_path, monkeypatch):
    key = tmp_path / "key"
    if not key.exists():
        key.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("PILOT_KEY_FILE", str(key))
    return TestClient(
        create_app(TOKEN, mode="colab", data_dir=tmp_path, run_worker=False),
        headers={"Authorization": "Bearer " + TOKEN},
    )


def fake_google(monkeypatch, code=200):
    seen = []

    def respond(self, method, url, **kwargs):
        assert method == "GET"
        path = urlparse(url).path
        seen.append(path)
        r = requests.Response()
        r.request = requests.Request(method, url).prepare()
        r.status_code = 200
        if path.endswith("/userinfo"):
            body = {"sub": "private-id", "email": "demo@example.invalid"}
        elif path.endswith("/ccu-info"):
            r.status_code = code
            r.headers["Retry-After"] = "120"
            body = {
                "currentBalance": 63.5,
                "consumptionRateHourly": 8,
                "assignmentsCount": 1,
            }
        elif path.endswith("/assignments"):
            body = {
                "assignments": [
                    {
                        "endpoint": "private-endpoint",
                        "variant": 1,
                        "accelerator": "A100",
                        "machineShape": 0,
                        "runtimeProxyInfo": {
                            "token": "private-proxy",
                            "tokenExpiresInSeconds": 60,
                            "url": "https://example.invalid",
                        },
                    }
                ]
            }
        else:
            raise AssertionError(path)
        r._content = json.dumps(body).encode()
        return r

    monkeypatch.setattr(ga.ReadSession, "request", respond)
    monkeypatch.setattr(
        ga,
        "exchange",
        lambda flow, code: Credentials(
            "private-access",
            refresh_token="private-refresh",
            client_id="test",
            client_secret="test",
            token_uri="https://oauth2.googleapis.com/token",
        ),
    )
    return seen


def authorize(c):
    info = send(c, "/api/v1/auth/google/start")
    url = urlparse(info["authorization_url"])
    assert url.hostname == "accounts.google.com"
    assert parse_qs(url.query)["code_challenge_method"] == ["S256"]
    payload = {"flow_id": info["flow_id"], "code": "private-code"}
    key = "flow-complete-key"
    account = send(c, "/api/v1/auth/google/complete", payload, key)
    assert send(c, "/api/v1/auth/google/complete", payload, key) == account
    return account["id"]


def test_readonly(tmp_path, monkeypatch, caplog):
    seen = fake_google(monkeypatch)
    with live_client(tmp_path, monkeypatch) as c:
        id = authorize(c)
        send(c, TASK, {"account_id": id}, status=501)
    with live_client(tmp_path, monkeypatch) as c:
        account = c.get("/api/v1/dashboard").json()["account"]
        assert (
            account["balance_cu"] == 63.5
            and account["rate"]["source"] == "provider_reported"
        )
        sessions = c.get("/api/v1/sessions")
        item = sessions.json()["items"][0]
        assert item["ownership"] == "external" and item["gpu"] == "A100"
        assert item["rate"]["source"] == "unavailable"
        assert "private-" not in sessions.text
        send(c, "/api/v1/sessions/" + item["id"] + "/stop", status=501)
        assert len(seen) == 3
        # Local template CRUD and read-only views work in colab mode without Google calls.
        created = send(
            c,
            "/api/v1/templates",
            {"name": "Saved ComfyUI", "kind": "comfyui", "parameters": {}},
        )
        assert c.get("/api/v1/templates").json()["total"] == 1
        assert c.get("/api/v1/templates/" + created["id"] + "/plan").status_code == 501
        send(
            c,
            "/api/v1/deployments",
            {"template_id": created["id"], "session_id": item["id"]},
            status=501,
        )
        assert c.get("/api/v1/scheduler/tasks").json()["total"] == 0
        assert c.get("/api/v1/deployments").json()["total"] == 0
        assert c.get("/api/v1/history").json()["total"] == 0
        assert (
            len(
                c.get("/api/v1/analytics?group_by=weekday_hour&limit=168").json()[
                    "items"
                ]
            )
            == 168
        )
        send(c, "/api/v1/templates/" + created["id"], method="DELETE")
        assert c.get("/api/v1/templates").json()["total"] == 0
        assert len(seen) == 3
        send(c, f"/api/v1/accounts/{id}/logout")
        assert c.get("/api/v1/accounts").json()["total"] == 0
    assert "private-" not in caplog.text
    assert b"private-" not in (tmp_path / "colab.sqlite").read_bytes()


@pytest.mark.parametrize(
    "code,expected",
    [(429, "rate_limited"), (401, "auth_expired"), (403, "permission_denied")],
)
def test_provider_errors(tmp_path, monkeypatch, code, expected):
    seen = fake_google(monkeypatch, code)
    with live_client(tmp_path, monkeypatch) as c:
        authorize(c)
        res = c.get("/api/v1/accounts")
        assert res.json()["code"] == expected
        if code == 429:
            assert res.headers["retry-after"] == "120"
            assert c.get("/api/v1/accounts").status_code == 429
            assert len(seen) == 2


def message(index, text, user=123, chat="private", age=0, callback=None):
    sender = {"id": user, "is_bot": False, "first_name": "Owner"}
    msg = {
        "message_id": index,
        "from": sender,
        "chat": {"id": user, "type": chat},
        "date": now() - timedelta(seconds=age),
        "text": text,
    }
    payload = (
        {"message": msg}
        if not callback
        else {
            "callback_query": {
                "from": sender,
                "id": "callback",
                "data": callback,
                "chat_instance": "demo",
                "message": msg,
            }
        }
    )
    return Update.model_validate({"update_id": index, **payload})


def test_telegram(tmp_path, monkeypatch):
    monkeypatch.setenv("PILOT_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("PILOT_TELEGRAM_USER_ID", "123")
    with client(tmp_path) as c:
        service = c.app.state.bot
        assert not service.status().enabled
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        assert service.process(message(1, "/g4", user=321)) is None
        assert service.process(message(2, "/g4", chat="group")) is None
        assert service.process(message(3, "/g4", age=300)) is None
        assert service.process(message(4, "/g4"))[0] == "[MOCK] queued"
        assert service.process(message(4, "/cancel")) is None
        tick(c)
        bot = AsyncMock()
        asyncio.run(service.notify(bot))
        asyncio.run(service.notify(bot))
        assert bot.send_message.await_count == 2
        id = c.get("/api/v1/dashboard").json()["session"]["id"]
        assert (
            service.process(message(5, "", callback="stop:unknown"))[0]
            == "[MOCK] conflict"
        )
        assert (
            service.process(message(6, "", callback="claim:" + id))[0]
            == "[MOCK] active"
        )
        import telegram_bot

        assert (
            service.process(message(7, "/extend 5"))[0]
            == "[MOCK] " + telegram_bot.EXTEND_FIXED_HINT
        )
        assert service.process(message(8, "/extend 10"))[0] == "[MOCK] active"
        assert service.process(message(9, "/stop"))[0] == "[MOCK] released"


def test_real_libraries_with_fake_transport(tmp_path, monkeypatch, caplog):
    import logging
    from urllib.parse import parse_qs

    from storage import Problem

    caplog.set_level(logging.DEBUG)
    seen = []

    def transport(self, request, **kwargs):
        url = urlparse(request.url)
        seen.append(url.path)
        r = requests.Response()
        r.status_code = 200
        r.request = request
        r.url = request.url
        r.headers["Content-Type"] = "application/json"
        if url.path.endswith("/token"):
            params = parse_qs(
                request.body.decode()
                if isinstance(request.body, bytes)
                else request.body
            )
            if "code" in params:
                assert params["code"] == ["private-code"] and "code_verifier" in params
            else:
                assert "refresh_token" in params
            data = {
                "access_token": "private-access",
                "refresh_token": "private-refresh",
                "expires_in": 3600,
                "token_type": "Bearer",
                "scope": " ".join(ga.SCOPES),
            }
        elif url.path.endswith("/userinfo"):
            data = {"sub": "private-sub"}
        elif url.path.endswith("/ccu-info"):
            data = {
                "currentBalance": 12,
                "consumptionRateHourly": 0,
                "assignmentsCount": 0,
            }
        elif url.path.endswith("/assignments"):
            data = {"assignments": []}
        else:
            raise AssertionError(url.path)
        r._content = json.dumps(data).encode()
        return r

    monkeypatch.setattr(requests.Session, "send", transport)
    with live_client(tmp_path, monkeypatch) as c:
        authorize(c)
        access = c.app.state.bot.access
        vault = access.vault()
        raw, email = json.loads(access.cipher.decrypt(vault.ciphertext.encode()))
        creds = Credentials.from_authorized_user_info(json.loads(raw))
        creds.expiry = (now() - timedelta(hours=1)).replace(tzinfo=None)
        with c.app.state.db.transaction(True) as s:
            s.save(access.seal(vault.id, creds, email))
        result = c.get("/api/v1/accounts")
        assert result.status_code == 200, result.text
        assert result.json()["items"][0]["balance_cu"] == 12
        assert len([p for p in seen if p.endswith("/token")]) == 2
        with ga.ReadSession(creds) as session, pytest.raises(Problem):
            session.get("https://colab.research.google.com/tun/m/assign")
    assert "private-" not in caplog.text


def test_lost_key_fails_closed(tmp_path, monkeypatch):
    fake_google(monkeypatch)
    with live_client(tmp_path, monkeypatch) as c:
        identifier = authorize(c)
    path = tmp_path / "key"
    original = path.read_bytes()
    path.write_bytes(Fernet.generate_key())
    with pytest.raises(ValueError, match="Cannot open"):
        live_client(tmp_path, monkeypatch)
    monkeypatch.delenv("PILOT_KEY_FILE")
    with pytest.raises(ValueError, match="required"):
        create_app(TOKEN, mode="colab", data_dir=tmp_path)
    path.write_bytes(original)
    with live_client(tmp_path, monkeypatch) as c:
        assert c.get("/api/v1/accounts").json()["items"][0]["id"] == identifier


def test_telegram_read_only(tmp_path, monkeypatch):
    monkeypatch.delenv("PILOT_BOT_TOKEN_FILE", raising=False)
    monkeypatch.setenv("PILOT_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("PILOT_TELEGRAM_USER_ID", "123")
    seen = fake_google(monkeypatch)
    with live_client(tmp_path, monkeypatch) as c:
        service = c.app.state.bot
        authorize(c)
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        for index, command in enumerate(
            ["/g4", "/h100", "/auto", "/stop", "/deploy", "/extend 60"]
        ):
            assert service.process(message(index, command)) == (
                "[Colab] 当前为只读模式，禁止执行申请或释放操作",
                None,
            )
        assert len(seen) == 1
        assert "63.5 CU" in service.process(message(10, "/balance"))[0]
        send(c, "/api/v1/telegram", {"enabled": False}, method="PUT")
        assert service.process(message(11, "/balance")) is None


def test_operator_samples(tmp_path, monkeypatch):
    from models import Metrics
    from telemetry import publish

    fake_google(monkeypatch)
    monkeypatch.setenv("PILOT_PROBE_DIR", str(tmp_path))
    with live_client(tmp_path, monkeypatch) as c:
        authorize(c)
        session = c.get("/api/v1/sessions").json()["items"][0]
        url = "/api/v1/sessions/" + session["id"]
        metrics = Metrics.model_validate(session["metrics"])
        assert metrics.source == "unavailable"
        metrics.sampled_at = now()
        metrics.source = "operator_ssh"
        metrics.gpu_percent = 12.5
        publish(tmp_path, "a" * 32, metrics)
        assert c.get(url + "/metrics").json()["source"] == "unavailable"
        publish(tmp_path, session["id"], metrics)
        assert c.get(url + "/metrics").json()["gpu_percent"] == 12.5
        assert c.get(url).json()["ownership"] == "external"
        assert (
            c.get("/api/v1/sessions").json()["items"][0]["metrics"]["source"]
            == "operator_ssh"
        )
        for seconds in (-61, 30):
            metrics.sampled_at = now() + timedelta(seconds=seconds)
            publish(tmp_path, session["id"], metrics)
            assert c.get(url + "/metrics").json()["source"] == "unavailable"
        (tmp_path / (session["id"] + ".json")).write_text("invalid")
        assert c.get(url + "/metrics").json()["source"] == "unavailable"
        with pytest.raises(ValueError):
            publish(tmp_path, "../x", metrics)
