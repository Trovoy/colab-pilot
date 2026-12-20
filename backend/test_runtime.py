import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

import runtime as rt
from main import create_app
from models import Event, Session, Task
from storage import now
from test_contract import check

TOKEN = "b" * 32
TASK = "/api/v1/scheduler/tasks"


def client(path, worker=False):
    return TestClient(
        create_app(TOKEN, mode="mock", data_dir=path, run_worker=worker),
        headers={"Authorization": "Bearer " + TOKEN},
    )


def send(c, url, body=None, key=None, status=200, method="POST"):
    res = c.request(
        method, url, json=body, headers={"Idempotency-Key": key or uuid4().hex}
    )
    assert res.status_code == status, res.text
    return res.json()


def tick(c):
    asyncio.run(rt.tick(c.app.state.db, rt.MockProvider()))


def test_lifecycle(tmp_path):
    with client(tmp_path) as c:
        key = uuid4().hex
        body = {"account_id": "mock"}
        task = send(c, TASK, body, key)
        assert task == send(c, TASK, body, key)
        assert send(c, TASK, {}, status=422)["code"] == "invalid_request"
        assert (
            send(c, TASK, dict(body, policy={}), key, 409)["code"]
            == "idempotency_conflict"
        )
        url = TASK + "/" + task["id"]
        send(c, url + "/pause")
        tick(c)
        assert c.get(url).json()["status"] == "paused"
    with client(tmp_path) as c:
        assert send(c, url + "/resume")["deadline"] == task["deadline"]
        tick(c)
        session = c.get("/api/v1/dashboard").json()["session"]
        check({"$ref": "#/components/schemas/Session"}, session)
        assert session["status"] == "unclaimed"
        base = "/api/v1/sessions/" + session["id"]
        assert send(c, base + "/claim")["claim_by"] is None
        send(c, base + "/extend", {"minutes": 61}, status=409)
        send(c, base + "/extend", {"minutes": 10})
        send(c, TASK, body, status=409)
        send(c, base + "/stop")
        assert c.get(url + "/logs").json()["total"] >= 4
        assert (
            c.get("/api/v1/history?gpu=G4").json()["items"][0]["session"]["status"]
            == "released"
        )
        assert c.get("/api/v1/accounts/mock").json()["assignment_count"] == 0


def test_recover(tmp_path):
    with client(tmp_path) as c:
        with ThreadPoolExecutor(2) as pool:

            def submit(_):
                return c.post(
                    TASK,
                    json={"account_id": "mock"},
                    headers={"Idempotency-Key": uuid4().hex},
                ).status_code

            assert sorted(pool.map(submit, range(2))) == [200, 409]
        rt.reserve(c.app.state.db)
    with client(tmp_path) as c:
        tick(c)
        tick(c)
        task = c.get(TASK).json()["items"][0]
        assert task["status"] == "reconciling" and task["attempts"] == 1
        send(c, TASK, {"account_id": "mock"}, status=409)
        send(c, TASK + "/" + task["id"] + "/cancel")


def test_deadlines(tmp_path):
    with client(tmp_path) as c:
        send(c, TASK, {"account_id": "mock"})
        db = c.app.state.db
        with db.transaction(True) as store:
            assert store.sql("PRAGMA journal_mode").scalar() == "wal"
            t = store.active(Task)
            t.deadline = now() - timedelta(seconds=1)
            store.save(t, True)
        tick(c)
        assert c.get(TASK).json()["items"][0]["status"] == "timed_out"
        send(c, TASK, {"account_id": "mock"})
        tick(c)
        with db.transaction(True) as store:
            s = store.active(Session)
            s.claim_by = now() - timedelta(seconds=1)
            store.save(s, True)
        tick(c)
        assert c.get("/api/v1/sessions").json()["items"][0]["status"] == "released"


def test_events(tmp_path, monkeypatch):
    monkeypatch.setenv("PILOT_ORIGIN", "https://testserver")
    with client(tmp_path) as c:
        send(c, TASK, {"account_id": "mock"})
        with c.websocket_connect(
            "/api/v1/ws", headers={"origin": "https://testserver"}
        ) as ws:
            ws.send_json({"type": "authenticate", "token": TOKEN, "after": 0})
            assert ws.receive_json() == {"type": "ready", "latest": 2}
            assert Event.model_validate(ws.receive_json()).type == "task.started"
            assert Event.model_validate(ws.receive_json()).log.message == "queued"


def test_settings(tmp_path):
    with client(tmp_path) as c:
        send(
            c,
            TASK,
            {"account_id": "mock", "policy": {"max_cu_per_hour": 1}},
            status=409,
        )
        send(c, "/api/v1/settings", {"reserve_cu": 1000}, method="PUT")
    with client(tmp_path) as c:
        assert (
            send(c, TASK, {"account_id": "mock"}, status=409)["code"] == "low_balance"
        )


def test_templates_and_analytics(tmp_path):
    base = "/api/v1/templates"
    runs = "/api/v1/deployments"
    with client(tmp_path) as c:
        send(c, base, {"name": "unsafe", "kind": "plugin"}, status=403)
        original = send(c, base, {"name": "clean", "kind": "clean"})
        path = base + "/" + original["id"]
        assert send(c, path + "/default")["is_default"]
        clone = send(c, path + "/copy")
        assert not clone["is_default"]
        data = c.get(path + "/export").json()
        send(c, base + "/import", data)
        send(c, TASK, {"account_id": "mock", "template_id": original["id"]})
        send(c, path, method="DELETE", status=409)
        tick(c)
        last = c.get(runs + "/last").json()
        assert last["configuration"] == data
        assert c.get(runs + "/" + last["id"] + "/logs").json()["total"] == 2
        send(c, "/api/v1/sessions/" + last["session_id"] + "/claim")
        send(c, path, dict(data, name="changed"), method="PUT")
        replay = send(c, runs + "/" + last["id"] + "/redeploy")
        assert replay["configuration"] == data
        assert c.get("/api/v1/dashboard").json()["last_deployment"] == replay
        assert c.get("/api/v1/analytics").json()["items"][0]["success_ratio"] == 1
        send(c, path, method="DELETE")
        assert c.get(path).status_code == 404


def test_split_month(tmp_path):
    from datetime import UTC, datetime

    with client(tmp_path) as c:
        send(c, TASK, {"account_id": "mock"})
        tick(c)
        with c.app.state.db.transaction(True) as store:
            s = store.active(Session)
            s.started_at = datetime(2025, 1, 31, 23, 30, tzinfo=UTC)
            s.ended_at = s.started_at + timedelta(hours=1)
            s.status = "released"
            store.save(s)
        result = c.get(
            "/api/v1/analytics?group_by=month&to=2025-03-01T00:00:00Z"
        ).json()
        assert [(b["key"], b["estimated_cu"]) for b in result["items"]] == [
            ("2025-02", 5),
            ("2025-01", 5),
        ]


def test_background_loop(tmp_path):
    import time

    with client(tmp_path, True) as c:
        send(c, TASK, {"account_id": "mock"})
        for _ in range(40):
            if c.get("/api/v1/dashboard").json()["session"]:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("worker did not allocate")
        assert c.get("/api/v1/system/health").json()["provider"] == "mock"


def test_ws_denied(tmp_path, monkeypatch):
    import pytest
    from starlette.websockets import WebSocketDisconnect

    monkeypatch.setenv("PILOT_ORIGIN", "https://testserver")
    with client(tmp_path) as c:
        for origin, code in [("https://other", 4403), ("https://testserver", 4401)]:
            with pytest.raises(WebSocketDisconnect) as err:
                with c.websocket_connect(
                    "/api/v1/ws", headers={"origin": origin}
                ) as ws:
                    ws.send_json({"type": "authenticate", "token": "invalid"})
                    ws.receive_json()
            assert err.value.code == code


def test_online_backup(tmp_path):
    import pytest

    from backup import snapshot

    saved = tmp_path / "saved.sqlite"
    with client(tmp_path) as c:
        t = send(c, TASK, {"account_id": "mock"})
        snapshot(tmp_path / "mock.sqlite", saved)
        with pytest.raises(FileExistsError):
            snapshot(tmp_path / "mock.sqlite", saved)
        send(c, TASK + "/" + t["id"] + "/cancel")
    restored = tmp_path / "restored"
    snapshot(saved, restored / "mock.sqlite")
    with client(restored) as c:
        assert c.get(TASK + "/" + t["id"]).json() == t


def test_backoff_survives_restart(tmp_path):
    from scheduler import ErrorCode, Rejected

    class Limited(rt.MockProvider):
        async def allocate(self, gpu):
            raise Rejected(ErrorCode.RATE_LIMITED, 600)

    with client(tmp_path) as c:
        t = send(c, TASK, {"account_id": "mock"})
        url = TASK + "/" + t["id"]
        before = now()
        asyncio.run(rt.tick(c.app.state.db, Limited()))
        waiting = Task.model_validate(c.get(url).json())
        assert (waiting.next_attempt_at - before).total_seconds() >= 600
        send(c, url + "/pause")
    with client(tmp_path) as c:
        assert send(c, url + "/resume")["status"] == "waiting"
        tick(c)
        assert Task.model_validate(c.get(url).json()).attempts == 1
        assert c.get("/api/v1/sessions").json()["total"] == 0


def test_mock_contract_coverage(tmp_path):
    from contract import paths

    with client(tmp_path) as c:
        missing = {
            (r.path, next(iter(r.methods)))
            for r in c.app.routes
            if getattr(r, "name", None) == "unsupported"
        }
        assert len(paths) > 0
        assert missing == {
            ("/api/v1/auth/google/start", "POST"),
            ("/api/v1/auth/google/complete", "POST"),
            ("/api/v1/accounts/{id}/logout", "POST"),
        }
