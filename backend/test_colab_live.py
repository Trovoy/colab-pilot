import asyncio
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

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
        cr.colab_exec.RuntimeExecutor,
        "run_python",
        lambda *a, **kw: (True, "NVIDIA A100-SXM4-40GB, 40536 MiB"),
    )
    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = reserve_default_a100(c, monkeypatch)

        def offline(*args):
            raise OSError()

        with monkeypatch.context() as m:
            m.setattr(runtime, "_unassign_remote", offline)
            asyncio.run(runtime.tick())
        with runtime.db.transaction(True) as store:
            assert store.active(cr.Task).status == "requesting"
            pending = store.all(cr.PendingHardware)[0]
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
