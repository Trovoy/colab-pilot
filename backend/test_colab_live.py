import asyncio
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from google.oauth2.credentials import Credentials

import colab_runtime as cr
import google_access as ga
from main import create_app
from models import ErrorCode
from scheduler import Rejected
from storage import now
from test_integrations import authorize
from test_runtime import TASK, TOKEN, send


@pytest.fixture(autouse=True)
def offline_kernel(monkeypatch):
    def execute(self, code, **kwargs):
        if "WATCHDOG_ARMED" in code:
            return True, "WATCHDOG_ARMED pid=123"
        if "WATCHDOG_RENEWED" in code:
            return True, "WATCHDOG_RENEWED"
        raise AssertionError("Unexpected kernel operation")

    monkeypatch.setattr(cr.colab_exec.RuntimeExecutor, "run_python", execute)


def fake_live_google(monkeypatch, *, initial_assignments=None, balance=100.0):
    state = {
        "assignments": list(initial_assignments or []),
        "balance": balance,
        "rate": 0.0,
        "unassigned": [],
        "assigned": [],
    }

    def respond(self, method, url, **kwargs):
        parsed = urlparse(url)
        path = parsed.path
        r = requests.Response()
        r.request = requests.Request(method, url).prepare()
        r.status_code = 200
        if path.endswith("/userinfo"):
            body = {"sub": "live-sub", "email": "owner@example.invalid"}
        elif path.endswith("/ccu-info"):
            body = {
                "currentBalance": state["balance"],
                "consumptionRateHourly": state["rate"],
                "assignmentsCount": len(state["assignments"]),
            }
        elif path.endswith("/assignments"):
            body = {"assignments": state["assignments"]}
        elif path == "/tun/m/assign":
            params = parse_qs(parsed.query)
            gpu = params["accelerator"][0]
            if method == "GET":
                body = {
                    "nbh": params["nbh"][0],
                    "token": "xsrf-assign",
                    "acc": gpu,
                    "variant": "GPU",
                }
            else:
                ep = f"m-s-{gpu.lower()}-live"
                state["assigned"].append((gpu, ep))
                entry = {
                    "endpoint": ep,
                    "variant": 1,
                    "accelerator": gpu,
                    "machineShape": 0,
                    "runtimeProxyInfo": {
                        "token": "proxy-tok",
                        "tokenExpiresInSeconds": 3600,
                        "url": "https://8080-gpu-t4-s-abc-asia-southeast1.prod.colab.dev",
                    },
                }
                state["assignments"].append(entry)
                state["rate"] = 1.96
                body = entry
        elif path.startswith("/tun/m/unassign/"):
            ep = path.split("/tun/m/unassign/", 1)[1]
            if method == "GET":
                body = {"token": "xsrf-unassign"}
            else:
                state["unassigned"].append(ep)
                state["assignments"] = [
                    a for a in state["assignments"] if a["endpoint"] != ep
                ]
                state["rate"] = 0.0
                body = {}
        else:
            raise AssertionError((method, url))
        r._content = json.dumps(body).encode()
        return r

    monkeypatch.setattr(ga.ReadSession, "request", respond)
    monkeypatch.setattr(cr.LiveSession, "request", respond)
    monkeypatch.setattr(
        ga,
        "exchange",
        lambda flow, code: Credentials(
            "live-access",
            refresh_token="live-refresh",
            client_id="test",
            client_secret="test",
            token_uri="https://oauth2.googleapis.com/token",
        ),
    )
    return state


def live_alloc_client(tmp_path, monkeypatch):
    key = tmp_path / "colab.key"
    if not key.exists():
        key.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("PILOT_KEY_FILE", str(key))
    monkeypatch.setenv("PILOT_COLAB_ALLOW_ALLOCATE", "true")
    return TestClient(
        create_app(TOKEN, mode="colab", data_dir=tmp_path, run_worker=False),
        headers={"Authorization": "Bearer " + TOKEN},
    )


def test_live_colab_t4_allocate_claim_extend_stop(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        account_id = authorize(c)
        gpus = c.get("/api/v1/gpus").json()["items"]
        assert all(g["selectable"] for g in gpus)

        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        preflight = send(
            c,
            "/api/v1/scheduler/preflight",
            {"account_id": account_id, "policy": policy},
        )
        assert preflight["allowed"] is True

        # Setting max_cu_per_hour without per-GPU quotes must still block honestly.
        blocked = send(
            c,
            "/api/v1/scheduler/preflight",
            {"account_id": account_id, "policy": {**policy, "max_cu_per_hour": 5}},
        )
        assert blocked["allowed"] is False and "rate_unknown" in blocked["blockers"]

        task = send(c, TASK, {"account_id": account_id, "policy": policy})
        assert task["status"] == "queued"

        access = c.app.state.bot.access
        asyncio.run(access.runtime.tick())

        dash = c.get("/api/v1/dashboard").json()
        assert dash["task"] is None
        session = dash["session"]
        assert session["ownership"] == "pilot"
        assert session["status"] == "unclaimed"
        assert session["gpu"] == "T4"
        assert "m-s-t4-live" not in json.dumps(session)

        # Logout must be refused while a Pilot-owned session is active.
        send(c, f"/api/v1/accounts/{account_id}/logout", status=409)

        # Claim, extend, poll live rate, then stop cleanly.
        assert send(c, f"/api/v1/sessions/{session['id']}/claim")["status"] == "active"
        assert (
            send(c, f"/api/v1/sessions/{session['id']}/extend", {"minutes": 15})[
                "status"
            ]
            == "active"
        )
        state["balance"] = 99.5
        access.cache = None
        asyncio.run(access.runtime.tick())
        updated = c.get(f"/api/v1/sessions/{session['id']}").json()
        assert updated["rate"]["source"] == "provider_reported"
        assert updated["rate"]["cu_per_hour"] == 1.96
        assert updated["estimated_cu"] == 0.5

        stopped = send(c, f"/api/v1/sessions/{session['id']}/stop")
        assert stopped["status"] == "released"
        assert state["unassigned"] == ["m-s-t4-live"]


def test_live_colab_never_stops_external_session(tmp_path, monkeypatch):
    external = {
        "endpoint": "m-s-external-user",
        "variant": 1,
        "accelerator": "A100",
        "machineShape": 0,
        "runtimeProxyInfo": {
            "token": "ext-tok",
            "tokenExpiresInSeconds": 3600,
            "url": "https://example.invalid",
        },
    }
    state = fake_live_google(monkeypatch, initial_assignments=[external])
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        sessions = c.get("/api/v1/sessions").json()["items"]
        assert len(sessions) == 1 and sessions[0]["ownership"] == "external"
        ext_logs = c.get(f"/api/v1/sessions/{sessions[0]['id']}/logs")
        assert ext_logs.status_code == 200 and ext_logs.json() == {
            "total": 0,
            "items": [],
        }
        assert c.get("/api/v1/sessions/nonexistent/logs").status_code == 404
        send(c, f"/api/v1/sessions/{sessions[0]['id']}/stop", status=403)
        send(c, f"/api/v1/sessions/{sessions[0]['id']}/claim", status=403)
        assert state["unassigned"] == []


def test_live_colab_auto_releases_unclaimed_and_low_balance(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch, balance=60.0)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        account_id = authorize(c)
        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        send(c, TASK, {"account_id": account_id, "policy": policy})
        access = c.app.state.bot.access
        asyncio.run(access.runtime.tick())

        # Drop balance to reserve (50 CU) -> next tick must auto-release!
        state["balance"] = 50.0
        access.cache = None
        asyncio.run(access.runtime.tick())
        assert state["unassigned"] == ["m-s-t4-live"]
        assert c.get("/api/v1/dashboard").json()["session"] is None

        # Allocate again and expire claim_by -> next tick must auto-release!
        state["balance"] = 80.0
        access.cache = None
        send(c, TASK, {"account_id": account_id, "policy": policy})
        asyncio.run(access.runtime.tick())
        with c.app.state.db.transaction(True) as store:
            from models import Session

            s = store.active(Session)
            s.claim_by = now() - timedelta(seconds=1)
            store.save(s, True)
        asyncio.run(access.runtime.tick())
        assert len(state["unassigned"]) == 2


def test_live_colab_telegram_callbacks(tmp_path, monkeypatch):
    from test_integrations import message

    monkeypatch.delenv("PILOT_BOT_TOKEN_FILE", raising=False)
    monkeypatch.setenv("PILOT_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("PILOT_TELEGRAM_USER_ID", "123")
    state = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        service = c.app.state.bot
        text, _ = service.process(message(1, "/g4"))
        assert "排队中" in text
        asyncio.run(service.access.runtime.tick())
        sid = c.get("/api/v1/dashboard").json()["session"]["id"]
        text, kb = service.process(message(2, "", callback="claim:" + sid))
        assert "运行中" in text and kb is not None
        text, kb = service.process(message(3, "", callback="extend:" + sid))
        assert "运行中" in text and kb is not None
        text, kb = service.process(message(4, "", callback="stop:" + sid))
        assert "已释放" in text and kb is None
        assert state["unassigned"] == ["m-s-g4-live"]


def test_region_parsing_and_real_deploy_and_watchdog(tmp_path, monkeypatch):
    import colab_exec

    assert (
        colab_exec.parse_region(
            "https://8080-gpu-t4-s-abc123-asia-southeast1.prod.colab.dev"
        )
        == "asia-southeast1"
    )
    assert colab_exec.parse_region("https://example.invalid") is None

    executed = []

    def fake_run_python(self, code, *, timeout=120.0):
        executed.append(code)
        if "WATCHDOG_ARMED" in code:
            return True, "WATCHDOG_ARMED pid=999"
        if "WATCHDOG_RENEWED" in code:
            return True, "WATCHDOG_RENEWED"
        if "RUNTIME_OK" in code:
            return True, "RUNTIME_OK"
        if "nvidia-smi" in code:
            return True, "Tesla T4, 15360 MiB"
        if "JUPYTER_READY" in code:
            return True, "JUPYTER_READY"
        if "SERVICE_STARTED" in code:
            return True, "SERVICE_STARTED pid=1001 port=8888"
        if "HEALTH_OK" in code:
            return True, "HEALTH_OK"
        return True, "OK"

    monkeypatch.setattr(colab_exec.RuntimeExecutor, "run_python", fake_run_python)
    fake_live_google(monkeypatch)

    with live_alloc_client(tmp_path, monkeypatch) as c:
        account_id = authorize(c)
        schemas = c.get("/api/v1/plugins/schemas").json()["items"]
        by_kind = {s["kind"]: s for s in schemas}
        assert by_kind["comfyui"]["deployable"] is True
        assert by_kind["jupyter"]["deployable"] is True
        assert by_kind["minimax_h3"]["deployable"] is False

        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        send(c, TASK, {"account_id": account_id, "policy": policy})
        access = c.app.state.bot.access
        asyncio.run(access.runtime.tick())
        # Second tick populates region from proxy URL and arms watchdog.
        access.cache = None
        asyncio.run(access.runtime.tick())
        session = c.get("/api/v1/dashboard").json()["session"]
        assert session["region"] == "asia-southeast1"
        assert session["watchdog"] == "armed"

        send(c, f"/api/v1/sessions/{session['id']}/claim")
        tpl = send(
            c,
            "/api/v1/templates",
            {"name": "Jupyter Lab", "kind": "jupyter", "parameters": {}},
        )
        dep = send(
            c,
            "/api/v1/deployments",
            {"template_id": tpl["id"], "session_id": session["id"]},
        )
        assert dep["status"] == "running"
        access.runtime._execute_deployment_sync(dep["id"])
        final = c.get(f"/api/v1/deployments/{dep['id']}").json()
        assert final["status"] == "succeeded"
        assert any(
            s["name"] == "health_check" and s["status"] == "succeeded"
            for s in final["stages"]
        )
        assert any("127.0.0.1" in code for code in executed)
        for code in executed:
            compile(code, "<remote>", "exec")
        service = next(code for code in executed if "SERVICE_STARTED" in code)
        assert "--ServerApp.port_retries=0" in service
        assert "--ServerApp.terminals_enabled=False" in service
        assert "--ServerApp.shutdown_no_activity_timeout=" in service


def reserve_default_a100(c, monkeypatch):
    account = authorize(c)
    send(c, TASK, {"account_id": account})
    runtime = c.app.state.bot.access.runtime

    async def unavailable(self, gpu):
        raise Rejected(ErrorCode.CAPACITY_EXHAUSTED)

    with monkeypatch.context() as patch:
        patch.setattr(cr.SingleAttempt, "allocate", unavailable)
        for expected in ("G4", "H100"):
            asyncio.run(runtime.tick())
            with runtime.db.transaction(True) as store:
                task = store.active(cr.Task)
                assert task.current_gpu == expected and task.status == "waiting"
                assert task.next_attempt_at > now()
                task.next_attempt_at = now()
                store.save(task, True)
    return runtime


def test_default_a100_measured_after_restart(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    readings = iter(["not ready", "NVIDIA A100-SXM4-80GB, 81920 MiB"])

    def probe(self, code, **kw):
        if "WATCHDOG_ARMED" in code:
            return True, "WATCHDOG_ARMED pid=123"
        if "WATCHDOG_RENEWED" in code:
            return True, "WATCHDOG_RENEWED"
        assert "nvidia-smi" in code
        return True, next(readings)

    monkeypatch.setattr(cr.colab_exec.RuntimeExecutor, "run_python", probe)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = reserve_default_a100(c, monkeypatch)
        asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            pending = store.all(cr.PendingHardware)[0]
            pending.retry_at = None
            store.save(pending)
            assert store.active(cr.Task).status == "requesting"
        assert not state["unassigned"]
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            assert store.active(cr.Session).gpu == "A100"
            assert store.all(cr.AttemptRecord)[0].vram_mib == 81920
            assert not store.all(cr.PendingHardware)
        assert len(state["assigned"]) == 1
        assert not state["unassigned"]


def test_default_a100_40g_retries_only_after_release(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    monkeypatch.setattr(
        cr.colab_exec,
        "probe_vram",
        lambda *a: 40536,
    )
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = reserve_default_a100(c, monkeypatch)

        def offline(*args):
            raise OSError()

        with monkeypatch.context() as m:
            m.setattr(runtime, "_unassign_remote", offline)
            asyncio.run(runtime.tick())
        # A missing inventory entry after an unsuccessful unassign is not an ACK.
        state["assignments"].clear()
        with runtime.db.transaction(True) as store:
            assert store.active(cr.Task).status == "requesting"
            pending = store.all(cr.PendingHardware)[0]
            assert not pending.release_acknowledged
            pending.retry_at = None
            store.save(pending)
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            task = store.active(cr.Task)
            assert task.status == "waiting" and task.error == "hardware_mismatch"
            assert task.next_attempt_at > now()
            assert store.all(cr.AttemptRecord)[0].vram_mib == 40536
        assert state["unassigned"] == ["m-s-a100-live"]
        assert len(state["assigned"]) == 1


def test_unreadable_vram_expires_without_reallocation(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    monkeypatch.setattr(
        cr.colab_exec.RuntimeExecutor,
        "run_python",
        lambda *a, **kw: (False, "unavailable"),
    )
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = reserve_default_a100(c, monkeypatch)
        asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            pending = store.all(cr.PendingHardware)[0]
            pending.retry_at = None
            pending.allocated_at -= timedelta(seconds=100)
            store.save(pending)
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            assert store.all(cr.Task)[0].error == "provider_unavailable"
            assert not store.active(cr.Task)
        assert state["unassigned"] == ["m-s-a100-live"]
        assert len(state["assigned"]) == 1


def test_release_survives_worker_error_and_restart(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            session = store.active(cr.Session)
            session.claim_by = now() - timedelta(seconds=1)
            store.save(session, True)

        def offline(*args):
            raise requests.ConnectionError("simulated")

        async def exercise():
            worker = asyncio.create_task(runtime.worker())
            try:
                for _ in range(100):
                    await asyncio.sleep(0.01)
                    with runtime.db.transaction() as store:
                        if store.active(cr.Session).status == "releasing":
                            break
                await asyncio.sleep(0.05)
                assert not worker.done()
            finally:
                worker.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await worker

        monkeypatch.setattr(runtime, "_unassign_remote", offline)
        asyncio.run(exercise())
        assert state["unassigned"] == []
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        with runtime.db.transaction(True) as store:
            assert store.active(cr.Session).status == "releasing"
            owned = store.get(cr.OwnedEndpoint, session.id)
            assert owned.release_retry_at > now()
            owned.release_retry_at = now()
            store.save(owned)
        asyncio.run(runtime.tick())
        assert state["unassigned"] == ["m-s-g4-live"]


def test_empty_inventory_then_late_assignment_never_reposts(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    original = cr.LiveSession.request
    late = []

    def delayed(self, method, url, **kwargs):
        response = original(self, method, url, **kwargs)
        if method == "POST" and urlparse(url).path == "/tun/m/assign":
            late.append(state["assignments"].pop())
            raise requests.ReadTimeout()
        return response

    monkeypatch.setattr(cr.LiveSession, "request", delayed)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        for present in [False, True, True]:
            if present:
                state["assignments"] = late
            with runtime.db.transaction(True) as store:
                task = store.active(cr.Task)
                assert task.status == "reconciling"
                task.next_attempt_at = now()
                store.save(task, True)
            asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            assert store.active(cr.Task).error == "ownership_unknown"
            assert not store.active(cr.Session)
        assert len(state["assigned"]) == 1
        assert not state["unassigned"]


def test_long_cooldown_records_overdue_cleanup(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    leases = []

    def arm(executor, sid, expires, hard):
        leases.append(expires)
        return True, "armed"

    monkeypatch.setattr(cr.colab_exec, "arm_watchdog", arm)
    monkeypatch.setattr(cr.colab_exec, "probe_vram", lambda *args: None)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = reserve_default_a100(c, monkeypatch)
        asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            task = store.active(cr.Task)
            pending = store.all(cr.PendingHardware)[0]
            assert leases == [pending.allocated_at.timestamp() + 120]
            pending.allocated_at -= timedelta(seconds=100)
            pending.retry_at = None
            store.save(pending)
            store.defer(task.account_id, 600)
        asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            pending = store.all(cr.PendingHardware)[0]
            assert pending.release_reason == "provider_unavailable"
            assert pending.retry_at == store.retry_at(task.account_id)
            assert store.active(cr.Task).error == "rate_limited"
            assert not state["unassigned"]
            store.sql("DELETE FROM records WHERE kind='Cooldown'")
            pending.retry_at = None
            store.save(pending)
        asyncio.run(runtime.tick())
        assert state["unassigned"] == ["m-s-a100-live"]
        assert len(state["assigned"]) == 1


@pytest.mark.parametrize("cancel", [False, True])
def test_same_notebook_recovers_late_assignment(tmp_path, monkeypatch, cancel):
    state = fake_live_google(monkeypatch)
    original = cr.LiveSession.request
    hashes = []

    def delayed(self, method, url, **kwargs):
        response = original(self, method, url, **kwargs)
        if urlparse(url).path == "/tun/m/assign":
            hashes.append(parse_qs(urlparse(url).query)["nbh"][0])
            if method == "POST":
                raise requests.ReadTimeout()
            if state["assignments"]:
                response._content = json.dumps(state["assignments"][0]).encode()
        return response

    monkeypatch.setattr(cr.LiveSession, "request", delayed)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            task = store.active(cr.Task)
            assert task.status == "reconciling"
            task.next_attempt_at = now()
            store.save(task, True)
        if cancel:
            assert send(c, f"{TASK}/{task.id}/cancel")["status"] == "reconciling"
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            if cancel:
                assert not store.active(cr.Session)
                assert store.get(cr.Task, task.id).status == "cancelled"
                assert not store.all(cr.CancelIntent)
                assert state["unassigned"] == ["m-s-g4-live"]
            else:
                assert store.active(cr.Session).gpu == "G4"
            assert not store.active(cr.Task)
        assert len(hashes) == 3 and len(set(hashes)) == 1
        assert len(state["assigned"]) == 1


def test_one_empty_snapshot_keeps_owned_session(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        assignment = state["assignments"].pop()
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            session = store.active(cr.Session)
            assert store.get(cr.OwnedEndpoint, session.id).missing_since
        state["assignments"].append(assignment)
        runtime.access.cache = None
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            assert store.active(cr.Session).id == session.id
            assert not store.get(cr.OwnedEndpoint, session.id).missing_since
        assert not state["unassigned"]


def test_verified_empty_returns_to_backoff(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)

    def timeout(*args, **kwargs):
        raise requests.ReadTimeout()

    monkeypatch.setattr(cr.client.Client, "_post_assignment", timeout)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            task = store.active(cr.Task)
            task.next_attempt_at = now()
            store.save(task, True)
            record = store.all(cr.AttemptRecord)[0]
            record.finished_at -= timedelta(seconds=61)
            store.save(record)
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            task = store.active(cr.Task)
            assert task.status == "waiting"
            assert task.error == "network_error"
            assert task.next_attempt_at > now()
        assert not state["assigned"]


def test_extend_sends_explicit_cap_and_reports_failure(tmp_path, monkeypatch):
    fake_live_google(monkeypatch)
    calls = []

    def renew(executor, owner, expires, *, extend=False):
        calls.append((owner, expires, extend))
        return len(calls) == 1, ""

    monkeypatch.setattr(cr.colab_exec, "renew_watchdog", renew)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            session = store.active(cr.Session)
        url = f"/api/v1/sessions/{session.id}"
        assert send(c, url + "/claim")["watchdog"] == "armed"
        assert send(c, url + "/extend", {"minutes": 15})["watchdog"] == "armed"
        assert calls == [(session.id, session.stop_at.timestamp() + 900, True)]
        assert send(c, url + "/extend", {"minutes": 5})["watchdog"] == "failed"


def test_release_respects_retry_after(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            session = store.active(cr.Session)

        def throttle(*args):
            response = requests.Response()
            response.status_code = 429
            response.headers["Retry-After"] = "600"
            raise cr.client.ColabRequestError("slow", None, response)

        with monkeypatch.context() as patch:
            patch.setattr(runtime, "_unassign_remote", throttle)
            with pytest.raises(cr.Problem):
                runtime.release_owned(session.id)
        with runtime.db.transaction(True) as store:
            assert store.retry_at(session.account_id) >= now() + timedelta(seconds=590)
            owned = store.get(cr.OwnedEndpoint, session.id)
            owned.release_retry_at = now()
            store.save(owned)
        asyncio.run(runtime.tick())
        assert state["unassigned"] == []


def test_claim_wins_over_stale_expiry_snapshot(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        kind, (session, owned) = runtime._reserve()
        assert kind == "session"
        send(c, f"/api/v1/sessions/{session.id}/claim")
        session.claim_by = now() - timedelta(seconds=1)
        asyncio.run(runtime._poll_session(session, owned))
        assert not state["unassigned"]
        with runtime.db.transaction() as store:
            assert store.active(cr.Session).status == "active"


def test_live_template_failure_retains_ownership(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        account = authorize(c)
        for path in ("/api/v1/scheduler/preflight", TASK):
            send(c, path, {"account_id": account, "template_id": "missing"}, status=404)
        assert not state["assigned"]
        tpl = send(
            c,
            "/api/v1/templates",
            {"name": "test", "kind": "jupyter", "parameters": {}},
        )
        send(c, TASK, {"account_id": account, "template_id": tpl["id"]})

        def fail(*args, **kwargs):
            raise ValueError("private")

        monkeypatch.setattr(runtime, "_create_deployment", fail)
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            session = store.active(cr.Session)
            assert session.status == "releasing"
            assert (
                store.get(cr.OwnedEndpoint, session.id).endpoint
                == state["assigned"][0][1]
            )
        asyncio.run(runtime.tick())
        assert state["unassigned"] == [state["assigned"][0][1]]


def test_live_unknown_rate_and_stop_key_conflict(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        account = authorize(c)
        key = "shared-key-abcdef"
        send(c, TASK, {"account_id": account}, key)
        asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            session = store.active(cr.Session)
            session.started_at -= timedelta(minutes=5)
            session.estimated_cu = 2.5
            store.save(session, True)
        url = f"/api/v1/sessions/{session.id}"
        assert c.get(url + "/logs?limit=1").json()["total"] >= 1
        assert (
            c.get("/api/v1/history").json()["items"][0]["session"]["estimated_cu"]
            == 2.5
        )
        assert c.get("/api/v1/dashboard").json()["session"]["uptime_seconds"] >= 300
        assert (
            c.get("/api/v1/analytics?group_by=gpu").json()["items"][0]["estimated_cu"]
            is None
        )
        send(c, url + "/stop", key=key, status=409)
        send(c, "/api/v1/auth/google/start", key=key, status=409)
        assert not state["unassigned"]
        state["assignments"].clear()
        runtime.access.cache = None
        send(c, TASK, {"account_id": account}, status=409)


def test_retry_failed_extension_after_restart(tmp_path, monkeypatch):
    fake_live_google(monkeypatch)
    calls = []

    def renew(executor, owner, expires, *, extend=False):
        calls.append((expires, extend))
        return len(calls) > 1, ""

    monkeypatch.setattr(cr.colab_exec, "renew_watchdog", renew)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            session = store.active(cr.Session)
        url = f"/api/v1/sessions/{session.id}"
        send(c, url + "/claim")
        send(c, url + "/extend", {"minutes": 100000}, status=409)
        result = send(c, url + "/extend", {"minutes": 10}, "retry-extension-key")
        assert result["watchdog"] == "failed"
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        with runtime.db.transaction(True) as store:
            owned = store.get(cr.OwnedEndpoint, session.id)
            owned.watchdog_retry_at = now()
            store.save(owned)
        asyncio.run(runtime.tick())
        replay = send(c, url + "/extend", {"minutes": 10}, "retry-extension-key")
        assert replay["stop_at"] == result["stop_at"]
        assert replay["watchdog"] == "armed"
        assert calls == [(session.stop_at.timestamp() + 600, True)] * 2


def test_budget_survives_topup_and_shrinks_lease(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        for balance in (72, 150, 147):
            state["balance"] = balance
            runtime.access.cache = None
            asyncio.run(runtime.tick())
            if balance == 72:
                with runtime.db.transaction() as store:
                    current = store.active(cr.Session)
                    assert (current.stop_at - now()).total_seconds() <= 3674
                    assert current.estimated_cu == 28
        assert len(state["unassigned"]) == 1


def test_telegram_gpu_floor_and_g4_alias():
    from types import SimpleNamespace

    from models import Policy
    from telegram_bot import select_gpu

    policy = Policy()
    select_gpu(policy, "a100")
    assert policy.priority[0].min_vram_mib == 80000
    executor = SimpleNamespace(
        run_python=lambda *a, **kw: (
            True,
            "NVIDIA RTX PRO 6000 Blackwell Server Edition, 97200 MiB",
        )
    )
    assert cr.colab_exec.probe_vram(executor, "G4") == 97200
    assert cr.colab_exec.probe_vram(executor, "A100") is None


def test_cancel_pending_hardware_after_restart(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    monkeypatch.setattr(cr.colab_exec, "probe_vram", lambda *args: None)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = reserve_default_a100(c, monkeypatch)
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            task = store.active(cr.Task)
        assert send(c, f"{TASK}/{task.id}/cancel")["status"] == "requesting"
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        with runtime.db.transaction(True) as store:
            pending = store.all(cr.PendingHardware)[0]
            pending.retry_at = now()
            store.save(pending)
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            assert store.get(cr.Task, task.id).status == "cancelled"
            assert not store.all(cr.CancelIntent)
            assert not store.all(cr.PendingHardware)
        assert state["unassigned"] == ["m-s-a100-live"]


def test_conflicting_oauth_key_never_exchanges_code(tmp_path, monkeypatch):
    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        key = "oauth-start-key-123"
        info = send(c, "/api/v1/auth/google/start", key=key)
        body = {"flow_id": info["flow_id"], "code": "test-code"}
        with monkeypatch.context() as patch:
            patch.setattr(
                ga, "exchange", lambda *args: pytest.fail("unexpected OAuth exchange")
            )
            send(c, "/api/v1/auth/google/complete", body, key, status=409)
        assert send(c, "/api/v1/auth/google/complete", body)["status"] == "connected"


def test_explicit_stop_cancels_deployment(tmp_path, monkeypatch):
    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        send(c, TASK, {"account_id": authorize(c)})
        asyncio.run(runtime.tick())
        with runtime.db.transaction() as store:
            sid = store.active(cr.Session).id
        url = f"/api/v1/sessions/{sid}"
        send(c, url + "/claim")
        tpl = send(
            c,
            "/api/v1/templates",
            {"name": "test", "kind": "jupyter", "parameters": {}},
        )
        dep = send(
            c, "/api/v1/deployments", {"session_id": sid, "template_id": tpl["id"]}
        )
        send(c, url + "/stop")
        assert c.get("/api/v1/deployments/" + dep["id"]).json()["status"] == "cancelled"


def test_extend_idempotent_replay_skips_external_read(tmp_path, monkeypatch):
    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        access = c.app.state.bot.access
        account_id = authorize(c)
        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        send(c, TASK, {"account_id": account_id, "policy": policy})
        asyncio.run(access.runtime.tick())
        sid = c.get("/api/v1/dashboard").json()["session"]["id"]
        send(c, f"/api/v1/sessions/{sid}/claim")
        # Ensure live rate is observed once.
        access.cache = None
        asyncio.run(access.runtime.tick())
        key = "extend-replay-idempotency-key"
        first = send(c, f"/api/v1/sessions/{sid}/extend", {"minutes": 10}, key)

        # Replay with same key and conflict with different payload must not hit Google.
        with monkeypatch.context() as patch:
            patch.setattr(
                access, "read", lambda: pytest.fail("unexpected external read")
            )
            replayed = send(c, f"/api/v1/sessions/{sid}/extend", {"minutes": 10}, key)
            assert replayed["stop_at"] == first["stop_at"]
            send(
                c,
                f"/api/v1/sessions/{sid}/extend",
                {"minutes": 20},
                key,
                status=409,
            )


def test_raise_max_session_cu_allowed_only_while_session_active(tmp_path, monkeypatch):
    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        access = c.app.state.bot.access
        account_id = authorize(c)
        base = c.get("/api/v1/settings").json()
        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        send(c, TASK, {"account_id": account_id, "policy": policy})
        # Active task: raising max_session_cu is still rejected.
        send(
            c,
            "/api/v1/settings",
            {**base, "max_session_cu": base["max_session_cu"] + 50},
            method="PUT",
            status=409,
        )
        asyncio.run(access.runtime.tick())
        sid = c.get("/api/v1/dashboard").json()["session"]["id"]
        # Unclaimed session: raising max_session_cu is still rejected.
        send(
            c,
            "/api/v1/settings",
            {**base, "max_session_cu": base["max_session_cu"] + 50},
            method="PUT",
            status=409,
        )
        send(c, f"/api/v1/sessions/{sid}/claim")
        # Active session: lowering or changing other fields is still rejected.
        send(
            c,
            "/api/v1/settings",
            {**base, "max_session_cu": base["max_session_cu"] - 5},
            method="PUT",
            status=409,
        )
        send(
            c,
            "/api/v1/settings",
            {
                **base,
                "max_session_cu": base["max_session_cu"] + 50,
                "reserve_cu": base["reserve_cu"] + 1,
            },
            method="PUT",
            status=409,
        )
        # Active session: raising ONLY max_session_cu succeeds and allows longer extend.
        raised = send(
            c,
            "/api/v1/settings",
            {**base, "max_session_cu": 150},
            method="PUT",
        )
        assert raised["max_session_cu"] == 150
        access.cache = None
        asyncio.run(access.runtime.tick())
        extended = send(c, f"/api/v1/sessions/{sid}/extend", {"minutes": 90})
        assert extended["status"] == "active"
