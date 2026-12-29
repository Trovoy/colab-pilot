import asyncio
import json
from datetime import timedelta

import colab_exec
import colab_runtime as cr
from storage import now
from test_colab_live import TASK, authorize, fake_live_google, live_alloc_client, send


def _sample_probe_json():
    return json.dumps(
        {
            "gpu_name": "NVIDIA RTX PRO 6000 Blackwell Server Edition",
            "vram_total_mib": 97887,
            "vram_used_mib": 1240,
            "gpu_percent": 12.5,
            "cpu_percent": 4.2,
            "memory_percent": 18.6,
            "disk_percent": 11.4,
            "sampled_at": now().isoformat().replace("+00:00", "Z"),
        }
    )


def test_parse_metrics_output_validates_and_guards_bad_payloads():
    parsed = colab_exec.parse_metrics_output("noise line\n" + _sample_probe_json())
    assert parsed is not None
    assert parsed.source == "operator_ssh"
    assert parsed.gpu_name == "NVIDIA RTX PRO 6000 Blackwell Server Edition"
    assert parsed.vram_total_mib == 97887
    assert parsed.vram_used_mib == 1240
    assert parsed.gpu_percent == 12.5
    assert parsed.cpu_percent == 4.2
    assert parsed.memory_percent == 18.6
    assert parsed.disk_percent == 11.4

    assert colab_exec.parse_metrics_output("") is None
    assert colab_exec.parse_metrics_output("not-json") is None
    assert colab_exec.parse_metrics_output("[]") is None
    assert colab_exec.parse_metrics_output("[" * 5000 + "]" * 5000) is None
    # vram_used_mib > vram_total_mib must be rejected
    bad_vram = json.dumps(
        {
            "gpu_name": "G4",
            "vram_total_mib": 1000,
            "vram_used_mib": 2000,
            "gpu_percent": 5.0,
            "cpu_percent": 1.0,
            "memory_percent": 1.0,
            "disk_percent": 1.0,
            "sampled_at": now().isoformat(),
        }
    )
    assert colab_exec.parse_metrics_output(bad_vram) is None


async def _tick_and_drain(runtime):
    await runtime.tick()
    pending = [
        t
        for t in asyncio.all_tasks()
        if t is not asyncio.current_task() and not t.done()
    ]
    if pending:
        await asyncio.gather(*pending)


def test_active_session_periodic_keepalive_updates_metrics_and_reschedules(
    tmp_path, monkeypatch
):
    fake_live_google(monkeypatch)
    probes = []

    def execute(self, code, **kwargs):
        if "WATCHDOG_ARMED" in code:
            return True, "WATCHDOG_ARMED"
        if "WATCHDOG_RENEWED" in code:
            return True, "WATCHDOG_RENEWED"
        if "gpu_snapshot" in code:
            probes.append(code)
            return True, _sample_probe_json()
        raise AssertionError("Unexpected kernel call")

    monkeypatch.setattr(cr.colab_exec.RuntimeExecutor, "run_python", execute)

    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        account_id = authorize(c)
        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        send(c, TASK, {"account_id": account_id, "policy": policy})
        asyncio.run(_tick_and_drain(runtime))
        sid = c.get("/api/v1/dashboard").json()["session"]["id"]
        send(c, f"/api/v1/sessions/{sid}/claim")

        # Watchdog sync just ran, so immediate tick must NOT fire a redundant probe.
        asyncio.run(_tick_and_drain(runtime))
        assert len(probes) == 0

        # Advance next_probe_at to the past: tick should run keep-alive + metrics probe.
        with runtime.db.transaction(True) as store:
            owned = store.get(cr.OwnedEndpoint, sid)
            owned.next_probe_at = now() - timedelta(seconds=1)
            store.save(owned)

        asyncio.run(_tick_and_drain(runtime))
        assert len(probes) == 1

        session = c.get("/api/v1/dashboard").json()["session"]
        assert session["status"] == "active"
        assert session["metrics"]["source"] == "operator_ssh"
        assert (
            session["metrics"]["gpu_name"]
            == "NVIDIA RTX PRO 6000 Blackwell Server Edition"
        )
        assert session["metrics"]["vram_total_mib"] == 97887
        assert session["metrics"]["vram_used_mib"] == 1240
        assert session["metrics"]["gpu_percent"] == 12.5
        assert session["metrics"]["cpu_percent"] == 4.2
        assert session["metrics"]["memory_percent"] == 18.6
        assert session["metrics"]["disk_percent"] == 11.4

        with runtime.db.transaction() as store:
            owned = store.get(cr.OwnedEndpoint, sid)
            assert owned.next_probe_at > now() + timedelta(seconds=200)


def test_keepalive_transient_failure_backs_off_without_releasing(tmp_path, monkeypatch):
    state = fake_live_google(monkeypatch)
    probe_calls = 0

    def execute(self, code, **kwargs):
        nonlocal probe_calls
        if "WATCHDOG_ARMED" in code:
            return True, "WATCHDOG_ARMED"
        if "WATCHDOG_RENEWED" in code:
            return True, "WATCHDOG_RENEWED"
        if "gpu_snapshot" in code:
            probe_calls += 1
            raise RuntimeError("transient proxy timeout")
        raise AssertionError("Unexpected kernel call")

    monkeypatch.setattr(cr.colab_exec.RuntimeExecutor, "run_python", execute)

    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        account_id = authorize(c)
        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        send(c, TASK, {"account_id": account_id, "policy": policy})
        asyncio.run(_tick_and_drain(runtime))
        sid = c.get("/api/v1/dashboard").json()["session"]["id"]
        send(c, f"/api/v1/sessions/{sid}/claim")

        with runtime.db.transaction(True) as store:
            owned = store.get(cr.OwnedEndpoint, sid)
            owned.next_probe_at = now() - timedelta(seconds=1)
            store.save(owned)

        asyncio.run(_tick_and_drain(runtime))
        assert probe_calls == 1
        assert not state["unassigned"]
        session = c.get("/api/v1/dashboard").json()["session"]
        assert session["status"] == "active"
        with runtime.db.transaction() as store:
            owned = store.get(cr.OwnedEndpoint, sid)
            assert (
                now() + timedelta(seconds=30)
                < owned.next_probe_at
                < now() + timedelta(seconds=90)
            )


def test_keepalive_never_runs_for_unclaimed_or_expired_sessions(tmp_path, monkeypatch):
    fake_live_google(monkeypatch)
    probe_calls = 0

    def execute(self, code, **kwargs):
        nonlocal probe_calls
        if "WATCHDOG_ARMED" in code:
            return True, "WATCHDOG_ARMED"
        if "WATCHDOG_RENEWED" in code:
            return True, "WATCHDOG_RENEWED"
        if "gpu_snapshot" in code:
            probe_calls += 1
            return True, _sample_probe_json()
        raise AssertionError("Unexpected kernel call")

    monkeypatch.setattr(cr.colab_exec.RuntimeExecutor, "run_python", execute)

    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        account_id = authorize(c)
        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        send(c, TASK, {"account_id": account_id, "policy": policy})
        asyncio.run(_tick_and_drain(runtime))
        sid = c.get("/api/v1/dashboard").json()["session"]["id"]

        # Unclaimed session must NOT be kept alive even if next_probe_at is due.
        with runtime.db.transaction(True) as store:
            owned = store.get(cr.OwnedEndpoint, sid)
            owned.next_probe_at = now() - timedelta(seconds=1)
            store.save(owned)
        asyncio.run(_tick_and_drain(runtime))
        assert probe_calls == 0

        # Claim then expire stop_at: must release, NOT keep alive.
        send(c, f"/api/v1/sessions/{sid}/claim")
        with runtime.db.transaction(True) as store:
            sess = store.get(cr.Session, sid)
            sess.stop_at = now() - timedelta(seconds=1)
            store.save(sess, True)
            owned = store.get(cr.OwnedEndpoint, sid)
            owned.next_probe_at = now() - timedelta(seconds=1)
            store.save(owned)
        asyncio.run(_tick_and_drain(runtime))
        assert probe_calls == 0
        assert c.get("/api/v1/dashboard").json()["session"] is None


def test_parse_metrics_handles_overflow_timestamp_and_invalid_output_backs_off(
    tmp_path, monkeypatch
):
    extreme_ts = json.dumps(
        {
            "gpu_name": "G4",
            "vram_total_mib": 97887,
            "vram_used_mib": 100,
            "gpu_percent": 1.0,
            "cpu_percent": 1.0,
            "memory_percent": 1.0,
            "disk_percent": 1.0,
            "sampled_at": "9999-12-31T23:59:59-12:00",
        }
    )
    assert colab_exec.parse_metrics_output(extreme_ts) is None

    fake_live_google(monkeypatch)

    def execute(self, code, **kwargs):
        if "WATCHDOG_ARMED" in code:
            return True, "WATCHDOG_ARMED"
        if "WATCHDOG_RENEWED" in code:
            return True, "WATCHDOG_RENEWED"
        if "gpu_snapshot" in code:
            return True, "not-valid-json"
        raise AssertionError("Unexpected kernel call")

    monkeypatch.setattr(cr.colab_exec.RuntimeExecutor, "run_python", execute)

    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        account_id = authorize(c)
        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        send(c, TASK, {"account_id": account_id, "policy": policy})
        asyncio.run(_tick_and_drain(runtime))
        sid = c.get("/api/v1/dashboard").json()["session"]["id"]
        send(c, f"/api/v1/sessions/{sid}/claim")

        with runtime.db.transaction(True) as store:
            owned = store.get(cr.OwnedEndpoint, sid)
            owned.next_probe_at = now() - timedelta(seconds=1)
            store.save(owned)

        asyncio.run(_tick_and_drain(runtime))
        with runtime.db.transaction() as store:
            owned = store.get(cr.OwnedEndpoint, sid)
            assert (
                now() + timedelta(seconds=30)
                < owned.next_probe_at
                < now() + timedelta(seconds=90)
            )


def test_sdk_logger_redacts_proxy_token_and_recheck_aborts_on_releasing(
    tmp_path, monkeypatch, caplog
):
    import logging

    logger = logging.getLogger("websocket")
    with caplog.at_level(logging.ERROR, logger="websocket"):
        logger.error(
            "failed wss://x.colab.dev/api?colab-runtime-proxy-token=super-secret-123&a=1"
        )
        logger.error("GET /api/kernels?token=secret-query-456 HTTP/1.1")
        logger.error("X-Colab-Runtime-Proxy-Token: secret-header-789")
    messages = [rec.getMessage() for rec in caplog.records]
    assert len(messages) == 3
    assert all("[REDACTED]" in m for m in messages)
    for leaked in ("super-secret-123", "secret-query-456", "secret-header-789"):
        assert all(leaked not in m for m in messages)

    fake_live_google(monkeypatch)
    probe_calls = 0

    def execute(self, code, **kwargs):
        nonlocal probe_calls
        if "WATCHDOG_ARMED" in code:
            return True, "WATCHDOG_ARMED"
        if "WATCHDOG_RENEWED" in code:
            return True, "WATCHDOG_RENEWED"
        if "gpu_snapshot" in code:
            probe_calls += 1
            return True, _sample_probe_json()
        raise AssertionError("Unexpected kernel call")

    monkeypatch.setattr(cr.colab_exec.RuntimeExecutor, "run_python", execute)

    with live_alloc_client(tmp_path, monkeypatch) as c:
        runtime = c.app.state.bot.access.runtime
        account_id = authorize(c)
        policy = {"priority": [{"gpu": "T4", "min_vram_mib": 0}], "min_vram_mib": 0}
        send(c, TASK, {"account_id": account_id, "policy": policy})
        asyncio.run(_tick_and_drain(runtime))
        sid = c.get("/api/v1/dashboard").json()["session"]["id"]
        send(c, f"/api/v1/sessions/{sid}/claim")

        with runtime.db.transaction() as store:
            tid = store.get(cr.OwnedEndpoint, sid).task_id

        orig_exec = runtime._executor

        def racing_executor(session_id):
            ex = orig_exec(session_id)
            # Simulate session transitioning to releasing while _executor() ran.
            with runtime.db.transaction(True) as store:
                sess = store.get(cr.Session, session_id)
                sess.status = "releasing"
                store.save(sess, True)
            return ex

        monkeypatch.setattr(runtime, "_executor", racing_executor)
        runtime._keepalive_probe_sync(sid, tid)
        assert probe_calls == 0
