import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import auto_schedule
import billing
import colab_runtime
import deployments
import main
import runtime
import storage
import telegram_bot
from main import create_app
from models import AutoSchedule, AutoScheduleInput, Policy, Session, Task
from storage import Problem
from telegram_bot import BOT_MENU
from test_colab_live import fake_live_google, live_alloc_client
from test_integrations import authorize, fake_google, message
from test_runtime import TASK, TOKEN, client, send, tick

SCHED = "/api/v1/scheduler/schedule"


def make_clock(monkeypatch, initial: datetime):
    box = [initial]

    def frozen():
        return box[0]

    for mod in (
        storage,
        runtime,
        colab_runtime,
        auto_schedule,
        main,
        telegram_bot,
        billing,
        deployments,
    ):
        if hasattr(mod, "now"):
            monkeypatch.setattr(mod, "now", frozen)
    return box


def count_events(c, name: str) -> int:
    with c.app.state.db.transaction() as store:
        return store.sql(
            "SELECT count(*) FROM events WHERE json_extract(payload,'$.type')=:t",
            t=name,
        ).scalar()


def test_window_math_same_day_overnight_weekdays_and_dst():
    # Same-day window in Asia/Taipei (UTC+8): 02:00-08:00 local == 18:00-00:00 UTC previous day.
    s = auto_schedule.AutoScheduleState(
        enabled=True,
        timezone="Asia/Taipei",
        start_time="02:00",
        end_time="08:00",
        weekdays=[1, 2, 3, 4, 5, 6, 7],
    )
    # 2026-12-21 17:59 UTC == 2026-12-22 01:59 +08:00 (before start)
    cur, nxt = auto_schedule.evaluate_windows(
        s, datetime(2026, 12, 21, 17, 59, tzinfo=UTC)
    )
    assert cur is None
    assert nxt.start == datetime(2026, 12, 21, 18, 0, tzinfo=UTC)
    assert nxt.end == datetime(2026, 12, 22, 0, 0, tzinfo=UTC)

    # Exact start -> active & pending
    at_start = datetime(2026, 12, 21, 18, 0, tzinfo=UTC)
    assert auto_schedule.evaluate_windows(s, at_start)[0] is not None
    assert auto_schedule.pending_window(s, at_start) is not None

    # 59 seconds before end -> active, NOT pending
    near_end = datetime(2026, 12, 21, 23, 59, 1, tzinfo=UTC)
    assert auto_schedule.evaluate_windows(s, near_end)[0] is not None
    assert auto_schedule.pending_window(s, near_end) is None

    # Exact end -> inactive
    at_end = datetime(2026, 12, 22, 0, 0, tzinfo=UTC)
    cur, nxt = auto_schedule.evaluate_windows(s, at_end)
    assert cur is None
    assert nxt.start == datetime(2026, 12, 22, 18, 0, tzinfo=UTC)

    # Overnight window keyed to start_time's weekday: Monday [1] 23:00-07:00
    overnight = auto_schedule.AutoScheduleState(
        enabled=True,
        timezone="Asia/Taipei",
        start_time="23:00",
        end_time="07:00",
        weekdays=[1],
    )
    # Monday 2026-12-21 23:30 +08:00 == 15:30 UTC -> active
    cur, _ = auto_schedule.evaluate_windows(
        overnight, datetime(2026, 12, 21, 15, 30, tzinfo=UTC)
    )
    assert cur is not None
    assert cur.start == datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
    assert cur.end == datetime(2026, 12, 21, 23, 0, tzinfo=UTC)

    # Tuesday 2026-12-22 03:00 +08:00 == 2026-12-21 19:00 UTC -> STILL active from Monday!
    cur2, _ = auto_schedule.evaluate_windows(
        overnight, datetime(2026, 12, 21, 19, 0, tzinfo=UTC)
    )
    assert cur2 == cur

    # Tuesday 2026-12-22 23:30 +08:00 == 2026-12-22 15:30 UTC -> inactive, next is next Monday
    cur3, nxt3 = auto_schedule.evaluate_windows(
        overnight, datetime(2026, 12, 22, 15, 30, tzinfo=UTC)
    )
    assert cur3 is None
    assert nxt3.start == datetime(2026, 12, 28, 15, 0, tzinfo=UTC)

    # Weekday subset [1, 3, 5]: Tuesday skips to Wednesday
    subset = auto_schedule.AutoScheduleState(
        enabled=True,
        timezone="UTC",
        start_time="02:00",
        end_time="04:00",
        weekdays=[1, 3, 5],
    )
    _, nxt_sub = auto_schedule.evaluate_windows(
        subset, datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
    )
    assert nxt_sub.start == datetime(2026, 12, 23, 2, 0, tzinfo=UTC)

    # DST spring-forward: America/New_York 2026-03-08 jumps 02:00 -> 03:00 EDT (07:00 UTC)
    ny = ZoneInfo("America/New_York")
    assert auto_schedule.local_to_utc(date(2026, 3, 8), 2, 30, ny) == datetime(
        2026, 3, 8, 7, 0, tzinfo=UTC
    )
    # 02:15-02:45 both collapse to 07:00 UTC -> skipped cleanly to 2026-03-09
    gap_sched = auto_schedule.AutoScheduleState(
        enabled=True,
        timezone="America/New_York",
        start_time="02:15",
        end_time="02:45",
        weekdays=[1, 2, 3, 4, 5, 6, 7],
    )
    cur_g, nxt_g = auto_schedule.evaluate_windows(
        gap_sched, datetime(2026, 3, 8, 6, 0, tzinfo=UTC)
    )
    assert cur_g is None
    assert nxt_g.start == datetime(2026, 3, 9, 6, 15, tzinfo=UTC)

    # 02:30-03:15 starts at 07:00 UTC (03:00 EDT) and ends at 07:15 UTC (03:15 EDT)
    span_sched = auto_schedule.AutoScheduleState(
        enabled=True,
        timezone="America/New_York",
        start_time="02:30",
        end_time="03:15",
        weekdays=[1, 2, 3, 4, 5, 6, 7],
    )
    cur_sp, _ = auto_schedule.evaluate_windows(
        span_sched, datetime(2026, 3, 8, 7, 5, tzinfo=UTC)
    )
    assert cur_sp is not None
    assert cur_sp.start == datetime(2026, 3, 8, 7, 0, tzinfo=UTC)
    assert cur_sp.end == datetime(2026, 3, 8, 7, 15, tzinfo=UTC)

    # DST fall-back: America/New_York 2026-11-01 01:30 occurs twice (05:30 UTC EDT & 06:30 UTC EST)
    fall_sched = auto_schedule.AutoScheduleState(
        enabled=True,
        timezone="America/New_York",
        start_time="01:30",
        end_time="03:00",
        weekdays=[1, 2, 3, 4, 5, 6, 7],
    )
    first_slot, _ = auto_schedule.evaluate_windows(
        fall_sched, datetime(2026, 11, 1, 5, 35, tzinfo=UTC)
    )
    assert first_slot.start == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert first_slot.end == datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
    fall_sched.last_window_key = first_slot.key
    # During second 01:30 (06:30 UTC EST), same window key prevents re-trigger
    assert (
        auto_schedule.pending_window(
            fall_sched, datetime(2026, 11, 1, 6, 35, tzinfo=UTC)
        )
        is None
    )


def test_api_validation_modes_and_editable_while_busy(tmp_path, monkeypatch):
    # Disabled mode: GET returns default disabled, PUT returns 501.
    with TestClient(
        create_app(TOKEN, mode="disabled"),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as c:
        res = c.get(SCHED)
        assert res.status_code == 200
        data = AutoSchedule.model_validate(res.json())
        assert data.enabled is False
        send(c, SCHED, {"enabled": True}, status=501, method="PUT")

    # Mock mode: PUT saves, idempotent replay/conflict, validation errors, editable while busy.
    with client(tmp_path) as c:
        default = c.get(SCHED).json()
        assert default["enabled"] is False
        key = uuid4().hex
        payload = {
            "enabled": True,
            "timezone": "Asia/Taipei",
            "start_time": "02:00",
            "end_time": "08:00",
            "weekdays": [5, 1, 3],
            "policy": None,
            "template_id": None,
        }
        saved = send(c, SCHED, payload, key=key, method="PUT")
        assert saved["enabled"] is True
        assert saved["weekdays"] == [1, 3, 5]
        assert count_events(c, "auto_schedule.updated") == 1
        assert send(c, SCHED, payload, key=key, method="PUT") == saved
        send(
            c,
            SCHED,
            {**payload, "enabled": False},
            key=key,
            status=409,
            method="PUT",
        )

        # Reject invalid configs
        for bad in (
            {**payload, "start_time": "05:00", "end_time": "05:00"},
            {**payload, "start_time": "25:00"},
            {**payload, "weekdays": [1, 1]},
            {**payload, "weekdays": []},
            {**payload, "timezone": "Not/A_Zone"},
            {
                **payload,
                "policy": {
                    "priority": [{"gpu": "G4"}],
                    "retry": {"initial_seconds": 180, "cap_seconds": 60},
                },
            },
        ):
            send(c, SCHED, bad, status=422, method="PUT")
        send(c, SCHED, {**payload, "template_id": "missing"}, status=404, method="PUT")
        h3 = send(
            c,
            "/api/v1/templates",
            {"name": "h3-draft", "kind": "minimax_h3", "parameters": {}},
        )
        send(c, SCHED, {**payload, "template_id": h3["id"]}, status=501, method="PUT")

        # Editable even while a task is active (unlike PUT /settings)
        task = send(c, TASK, {"account_id": "mock"})
        assert task["status"] == "queued"
        toggled = send(c, SCHED, {**payload, "enabled": False}, method="PUT")
        assert toggled["enabled"] is False

    # Read-only Colab mode: GET & PUT enabled=False succeed; PUT enabled=True returns 501.
    key_file = tmp_path / "ro.key"
    key_file.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("PILOT_KEY_FILE", str(key_file))
    monkeypatch.delenv("PILOT_COLAB_ALLOW_ALLOCATE", raising=False)
    fake_google(monkeypatch)
    with TestClient(
        create_app(TOKEN, mode="colab", data_dir=tmp_path / "ro", run_worker=False),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as c:
        assert c.get(SCHED).status_code == 200
        off = send(
            c, SCHED, {"enabled": False, "timezone": "Asia/Taipei"}, method="PUT"
        )
        assert off["enabled"] is False
        send(
            c,
            SCHED,
            {"enabled": True, "timezone": "Asia/Taipei"},
            status=501,
            method="PUT",
        )


def test_mock_worker_lifecycle_dedup_busy_and_recovery(tmp_path, monkeypatch):
    clock = make_clock(monkeypatch, datetime(2026, 12, 22, 1, 0, tzinfo=UTC))
    with client(tmp_path) as c:
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "02:00",
                "end_time": "04:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
            },
            method="PUT",
        )
        # Outside window -> no trigger
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

        # Inside window -> triggers once with deadline == window.end
        clock[0] = datetime(2026, 12, 22, 2, 10, tzinfo=UTC)
        tick(c)
        view = c.get(SCHED).json()
        assert view["last_outcome"] == "triggered"
        assert view["last_task_id"] is not None
        task_id = view["last_task_id"]
        task = c.get(f"{TASK}/{task_id}").json()
        assert task["deadline"] == "2026-12-22T04:00:00Z"
        assert count_events(c, "task.started") == 1

        # Cancel task -> MUST NOT re-trigger inside same window
        send(c, f"{TASK}/{task_id}/cancel")
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

        # Toggle off and back on inside same window -> MUST NOT re-trigger
        base = {
            "timezone": "UTC",
            "start_time": "02:00",
            "end_time": "04:00",
            "weekdays": [1, 2, 3, 4, 5, 6, 7],
        }
        send(c, SCHED, {**base, "enabled": False}, method="PUT")
        send(c, SCHED, {**base, "enabled": True}, method="PUT")
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

    # Reopen SQLite (simulate VPS restart) inside same window -> still deduped
    with client(tmp_path) as c:
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

        # Next day triggers again; allocate and stop session -> still no re-trigger same day
        clock[0] = datetime(2026, 12, 23, 2, 5, tzinfo=UTC)
        tick(c)  # triggers task
        new_tid = c.get(SCHED).json()["last_task_id"]
        assert new_tid != task_id
        tick(c)  # dispatches mock allocation
        sess = c.get("/api/v1/dashboard").json()["session"]
        assert sess is not None
        send(c, f"/api/v1/sessions/{sess['id']}/stop")
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

        # Day 3: active manual task when window opens -> skipped_busy; cancelling doesn't surprise-trigger
        clock[0] = datetime(2026, 12, 24, 1, 50, tzinfo=UTC)
        manual = send(c, TASK, {"account_id": "mock"})
        send(c, f"{TASK}/{manual['id']}/pause")
        clock[0] = datetime(2026, 12, 24, 2, 5, tzinfo=UTC)
        tick(c)
        assert c.get(SCHED).json()["last_outcome"] == "skipped_busy"
        send(c, f"{TASK}/{manual['id']}/cancel")
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

        # Day 4: blocked by rate_exceeded -> editing policy clears blocked key and triggers
        clock[0] = datetime(2026, 12, 25, 2, 5, tzinfo=UTC)
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "02:00",
                "end_time": "04:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": {"priority": [{"gpu": "G4"}], "max_cu_per_hour": 5},
            },
            method="PUT",
        )
        tick(c)
        blocked = c.get(SCHED).json()
        assert blocked["last_outcome"] == "skipped_blocked"
        assert blocked["last_error"] == "rate_exceeded"
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "02:00",
                "end_time": "04:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": {"priority": [{"gpu": "G4"}], "max_cu_per_hour": 20},
            },
            method="PUT",
        )
        tick(c)
        recovered = c.get(SCHED).json()
        assert recovered["last_outcome"] == "triggered"


def subdir(tmp_path, name):
    p = tmp_path / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def test_colab_live_auto_schedule_guards(tmp_path, monkeypatch):
    clock = make_clock(monkeypatch, datetime(2026, 12, 22, 2, 10, tzinfo=UTC))
    fake = fake_live_google(monkeypatch, balance=100.0)
    base = {
        "enabled": True,
        "timezone": "UTC",
        "start_time": "02:00",
        "end_time": "04:00",
        "weekdays": [1, 2, 3, 4, 5, 6, 7],
    }

    # 1. No vaulted Google account -> skipped_no_account, zero event spam on repeated backoff checks.
    with live_alloc_client(subdir(tmp_path, "noacct"), monkeypatch) as c:
        send(c, SCHED, base, method="PUT")
        before = count_events(c, "auto_schedule.updated")
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert c.get(SCHED).json()["last_outcome"] == "skipped_no_account"
        after_first = count_events(c, "auto_schedule.updated")
        assert after_first == before + 1
        clock[0] += timedelta(seconds=120)
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert count_events(c, "auto_schedule.updated") == after_first
        assert fake["assigned"] == []

    # 2. Connected account with 0 assignments -> triggers queued task capped at window.end.
    with live_alloc_client(subdir(tmp_path, "ok"), monkeypatch) as c:
        authorize(c)
        send(c, SCHED, base, method="PUT")
        asyncio.run(c.app.state.bot.access.runtime.tick())
        view = c.get(SCHED).json()
        assert view["last_outcome"] == "triggered"
        task = c.get(f"{TASK}/{view['last_task_id']}").json()
        assert task["deadline"] == "2026-12-22T04:00:00Z"
        assert task["status"] == "queued"
        assert fake["assigned"] == []

    # 3. External Chrome session -> skipped_busy (conflict), no repeated access.read() calls.
    with live_alloc_client(subdir(tmp_path, "ext"), monkeypatch) as c:
        authorize(c)
        fake["assignments"] = [
            {
                "endpoint": "external-ep",
                "variant": 1,
                "accelerator": "L4",
                "machineShape": 0,
                "runtimeProxyInfo": {
                    "token": "t",
                    "tokenExpiresInSeconds": 60,
                    "url": "https://example.invalid",
                },
            }
        ]
        send(c, SCHED, base, method="PUT")
        reads = 0
        orig_read = c.app.state.bot.access.read

        def counting_read():
            nonlocal reads
            reads += 1
            return orig_read()

        monkeypatch.setattr(c.app.state.bot.access, "read", counting_read)
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert c.get(SCHED).json()["last_outcome"] == "skipped_busy"
        assert reads == 1
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert reads == 1
        assert fake["assigned"] == []
    fake["assignments"] = []

    # 4. Transient error -> backoff (consume_window=False), retries and succeeds after backoff.
    with live_alloc_client(subdir(tmp_path, "transient"), monkeypatch) as c:
        authorize(c)
        send(c, SCHED, base, method="PUT")
        orig_read = c.app.state.bot.access.read
        calls = 0

        def flaky_read():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise Problem("provider_unavailable", 503)
            return orig_read()

        monkeypatch.setattr(c.app.state.bot.access, "read", flaky_read)
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert c.get(SCHED).json()["last_outcome"] == "skipped_error"
        # Immediate next tick respects backoff and does NOT hit Google again
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert calls == 1
        clock[0] += timedelta(seconds=65)
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert calls == 2
        assert c.get(SCHED).json()["last_outcome"] == "triggered"

    # 5. Deleted template at trigger time -> skipped_blocked (not_found).
    with live_alloc_client(subdir(tmp_path, "tpl"), monkeypatch) as c:
        authorize(c)
        tpl = send(
            c,
            "/api/v1/templates",
            {"name": "temp-clean", "kind": "clean", "parameters": {}},
        )
        send(c, SCHED, {**base, "template_id": tpl["id"]}, method="PUT")
        send(c, f"/api/v1/templates/{tpl['id']}", method="DELETE")
        asyncio.run(c.app.state.bot.access.runtime.tick())
        view = c.get(SCHED).json()
        assert view["last_outcome"] == "skipped_blocked"
        assert view["last_error"] == "not_found"

    # 6. TOCTOU: disabling schedule while access.read() is in-flight prevents task creation.
    with live_alloc_client(subdir(tmp_path, "toctou"), monkeypatch) as c:
        authorize(c)
        send(c, SCHED, base, method="PUT")
        orig_read = c.app.state.bot.access.read

        def disabling_read():
            res = orig_read()
            with c.app.state.db.transaction(True) as store:
                st = auto_schedule.load(store)
                st.enabled = False
                store.save(st)
            return res

        monkeypatch.setattr(c.app.state.bot.access, "read", disabling_read)
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert c.get("/api/v1/dashboard").json()["task"] is None


def test_telegram_daily_mock_live_and_readonly(tmp_path, monkeypatch):
    monkeypatch.delenv("PILOT_BOT_TOKEN_FILE", raising=False)
    monkeypatch.setenv("PILOT_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("PILOT_TELEGRAM_USER_ID", "123")
    monkeypatch.setenv("PILOT_TIMEZONE", "Asia/Taipei")
    assert "daily" in {item.command for item in BOT_MENU}

    # Mock mode
    with client(tmp_path / "mock") as c:
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        bot = c.app.state.bot
        text, kb = bot.process(message(1, "/daily"))
        assert "已关闭" in text
        assert kb.inline_keyboard[0][0].callback_data == "daily_toggle:on"

        text, kb = bot.process(message(2, "/daily 23:00-07:00 g4"))
        assert "已开启" in text and "23:00–07:00" in text and "G4" in text
        assert kb.inline_keyboard[0][0].callback_data == "daily_toggle:off"

        status_text, _ = bot.process(message(3, "/status"))
        assert "23:00–07:00" in status_text

        text, _ = bot.process(message(4, "/daily 2:00~8:00 auto"))
        assert "02:00–08:00" in text and "默认顺位" in text

        bad, _ = bot.process(message(5, "/daily 05:00-05:00"))
        assert "用法" in bad

        text, _ = bot.process(message(6, "", callback="daily_toggle:off"))
        assert "已关闭" in text
        assert c.get(SCHED).json()["enabled"] is False

        text, _ = bot.process(message(7, "", callback="daily_toggle:on"))
        assert "已开启" in text
        assert c.get(SCHED).json()["enabled"] is True

        text, _ = bot.process(message(8, "/daily off"))
        assert "已关闭" in text

        text, _ = bot.process(message(9, "/daily on"))
        assert "已开启" in text

    # Live Colab mode (zero assignments)
    fake = fake_live_google(monkeypatch)
    with live_alloc_client(subdir(tmp_path, "live"), monkeypatch) as c:
        authorize(c)
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        bot = c.app.state.bot
        text, kb = bot.process(message(1, "/daily 02:00-08:00 g4"))
        assert "已开启" in text and "G4" in text
        assert kb.inline_keyboard[0][0].callback_data == "daily_toggle:off"
        status_text, _ = bot.process(message(2, "/status"))
        assert "每日开抢" in status_text and "02:00–08:00" in status_text
        text, _ = bot.process(message(3, "", callback="daily_toggle:off"))
        assert "已关闭" in text
        assert fake["assigned"] == []

    # Read-only Colab mode: view and off allowed; on / window edits refused.
    key_file = tmp_path / "ro.key"
    key_file.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("PILOT_KEY_FILE", str(key_file))
    monkeypatch.delenv("PILOT_COLAB_ALLOW_ALLOCATE", raising=False)
    fake_google(monkeypatch)
    with TestClient(
        create_app(TOKEN, mode="colab", data_dir=tmp_path / "ro", run_worker=False),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as c:
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        bot = c.app.state.bot
        view_text, view_kb = bot.process(message(1, "/daily"))
        assert "只读" in view_text and view_kb is None
        off_text, _ = bot.process(message(2, "/daily off"))
        assert "已关闭" in off_text
        off_cb, _ = bot.process(message(3, "", callback="daily_toggle:off"))
        assert "已关闭" in off_cb
        refuse_on, _ = bot.process(message(4, "/daily on"))
        assert "只读" in refuse_on
        refuse_set, _ = bot.process(message(5, "/daily 02:00-08:00"))
        assert "只读" in refuse_set
        assert c.get(SCHED).json()["enabled"] is False


def test_blocker1_active_window_edit_rebinds_key(tmp_path, monkeypatch):
    clock = make_clock(monkeypatch, datetime(2026, 12, 22, 2, 1, tzinfo=UTC))
    base = {"enabled": True, "timezone": "UTC", "weekdays": [1, 2, 3, 4, 5, 6, 7]}
    with client(tmp_path) as c:
        send(
            c, SCHED, {**base, "start_time": "02:00", "end_time": "08:00"}, method="PUT"
        )
        tick(c)
        first = c.get(SCHED).json()
        assert first["last_outcome"] == "triggered"
        tid = first["last_task_id"]

        # Task still active: shortening end_time keeps last_outcome == triggered (not skipped_busy).
        send(c, f"{TASK}/{tid}/pause")
        clock[0] = datetime(2026, 12, 22, 2, 10, tzinfo=UTC)
        send(
            c, SCHED, {**base, "start_time": "02:00", "end_time": "07:00"}, method="PUT"
        )
        tick(c)
        assert c.get(SCHED).json()["last_outcome"] == "triggered"

        # Cancel task, shorten end_time again (and via off -> edit -> on): MUST NOT re-trigger.
        send(c, f"{TASK}/{tid}/cancel")
        clock[0] = datetime(2026, 12, 22, 3, 5, tzinfo=UTC)
        send(
            c, SCHED, {**base, "start_time": "02:00", "end_time": "06:00"}, method="PUT"
        )
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

        send(
            c,
            SCHED,
            {**base, "enabled": False, "start_time": "02:00", "end_time": "05:00"},
            method="PUT",
        )
        send(
            c,
            SCHED,
            {**base, "enabled": True, "start_time": "02:00", "end_time": "05:00"},
            method="PUT",
        )
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

        # Two-step edit (move out of range, then back inside old window) still stays deduped.
        send(
            c, SCHED, {**base, "start_time": "02:00", "end_time": "03:00"}, method="PUT"
        )
        send(
            c, SCHED, {**base, "start_time": "02:00", "end_time": "06:30"}, method="PUT"
        )
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

        # After old window ends (08:05), configuring a new window 08:00-10:00 triggers.
        clock[0] = datetime(2026, 12, 22, 8, 5, tzinfo=UTC)
        send(
            c, SCHED, {**base, "start_time": "08:00", "end_time": "10:00"}, method="PUT"
        )
        tick(c)
        after = c.get(SCHED).json()
        assert after["last_outcome"] == "triggered"
        assert after["last_task_id"] != tid


def test_blocker2_expired_task_and_session_handoff(tmp_path, monkeypatch):
    base = {
        "enabled": True,
        "timezone": "UTC",
        "start_time": "02:00",
        "end_time": "08:00",
        "weekdays": [1, 2, 3, 4, 5, 6, 7],
    }

    # Mock expired manual task hands off to daily window cleanly.
    clock = make_clock(monkeypatch, datetime(2026, 12, 22, 1, 50, tzinfo=UTC))
    with client(subdir(tmp_path, "mock-task")) as c:
        manual = send(c, TASK, {"account_id": "mock"})
        with c.app.state.db.transaction(True) as store:
            t = store.get(Task, manual["id"])
            t.deadline = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
            t.status = "waiting"
            t.next_attempt_at = datetime(2026, 12, 22, 2, 5, tzinfo=UTC)
            store.save(t, True)
        send(c, SCHED, base, method="PUT")
        clock[0] = datetime(2026, 12, 22, 2, 0, 1, tzinfo=UTC)
        tick(c)  # times out manual task without skipped_busy
        assert c.get(f"{TASK}/{manual['id']}").json()["status"] == "timed_out"
        assert c.get(SCHED).json()["last_outcome"] is None
        tick(c)  # triggers daily window!
        view = c.get(SCHED).json()
        assert view["last_outcome"] == "triggered"
        assert view["last_task_id"] != manual["id"]

    # Mock expired Pilot session hands off to daily window cleanly.
    clock[0] = datetime(2026, 12, 22, 1, 50, tzinfo=UTC)
    with client(subdir(tmp_path, "mock-sess")) as c:
        send(c, TASK, {"account_id": "mock"})
        tick(c)
        sess = c.get("/api/v1/dashboard").json()["session"]
        assert sess is not None
        with c.app.state.db.transaction(True) as store:
            s = store.get(Session, sess["id"])
            s.stop_at = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
            s.claim_by = None
            store.save(s, True)
        send(c, SCHED, base, method="PUT")
        clock[0] = datetime(2026, 12, 22, 2, 0, 1, tzinfo=UTC)
        tick(c)  # releases expired session without skipped_busy
        assert c.get(f"/api/v1/sessions/{sess['id']}").json()["status"] == "released"
        assert c.get(SCHED).json()["last_outcome"] is None
        tick(c)  # triggers daily window!
        assert c.get(SCHED).json()["last_outcome"] == "triggered"

    # Colab live: expired manual task and releasing Pilot session do not mark skipped_busy.
    fake_live_google(monkeypatch, balance=100.0)
    clock[0] = datetime(2026, 12, 22, 1, 50, tzinfo=UTC)
    with live_alloc_client(subdir(tmp_path, "live-task"), monkeypatch) as c:
        acct = authorize(c)
        manual = send(c, TASK, {"account_id": acct})
        with c.app.state.db.transaction(True) as store:
            t = store.get(Task, manual["id"])
            t.deadline = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
            t.status = "waiting"
            t.next_attempt_at = datetime(2026, 12, 22, 2, 5, tzinfo=UTC)
            store.save(t, True)
        send(c, SCHED, base, method="PUT")
        clock[0] = datetime(2026, 12, 22, 2, 0, 1, tzinfo=UTC)
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert c.get(f"{TASK}/{manual['id']}").json()["status"] == "timed_out"
        assert c.get(SCHED).json()["last_outcome"] is None

    clock[0] = datetime(2026, 12, 22, 2, 0, 1, tzinfo=UTC)
    with live_alloc_client(subdir(tmp_path, "live-rel"), monkeypatch) as c:
        acct = authorize(c)
        with c.app.state.db.transaction(True) as store:
            store.save(
                colab_runtime.OwnedEndpoint(
                    id="s-rel",
                    account_id=acct,
                    endpoint="ep-rel",
                    task_id="t-rel",
                    release_retry_at=datetime(2026, 12, 22, 2, 5, tzinfo=UTC),
                )
            )
            store.save(
                Session(
                    id="s-rel",
                    account_id=acct,
                    task_id="t-rel",
                    ownership="pilot",
                    status="releasing",
                    gpu="T4",
                    region=None,
                    metrics=colab_runtime.empty_metrics(),
                    rate=colab_runtime.unavailable_rate(),
                    estimated_cu=0,
                    started_at=datetime(2026, 12, 22, 1, 0, tzinfo=UTC),
                    uptime_seconds=3600,
                    claim_by=None,
                    stop_at=datetime(2026, 12, 22, 2, 0, tzinfo=UTC),
                    ended_at=None,
                    watchdog="unavailable",
                    access="unavailable",
                ),
                True,
            )
        send(c, SCHED, base, method="PUT")
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert c.get(SCHED).json()["last_outcome"] is None


def test_blocker3_deleted_template_never_locks_disable(tmp_path, monkeypatch):
    monkeypatch.delenv("PILOT_BOT_TOKEN_FILE", raising=False)
    monkeypatch.setenv("PILOT_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("PILOT_TELEGRAM_USER_ID", "123")
    monkeypatch.setenv("PILOT_TIMEZONE", "Asia/Taipei")

    with client(subdir(tmp_path, "mock")) as c:
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        tpl = send(
            c,
            "/api/v1/templates",
            {"name": "temp", "kind": "clean", "parameters": {}},
        )
        base = {
            "timezone": "America/New_York",
            "start_time": "02:00",
            "end_time": "08:00",
            "weekdays": [1, 2, 3, 4, 5, 6, 7],
            "template_id": tpl["id"],
        }
        send(c, SCHED, {**base, "enabled": True}, method="PUT")
        send(c, f"/api/v1/templates/{tpl['id']}", method="DELETE")

        # Re-enabling or supplying a different missing template is still rejected with 404.
        send(c, SCHED, {**base, "enabled": True}, status=404, method="PUT")
        send(
            c,
            SCHED,
            {**base, "enabled": False, "template_id": "other-missing"},
            status=404,
            method="PUT",
        )
        # Disabling with old deleted template_id heals it to None.
        off = send(c, SCHED, {**base, "enabled": False}, method="PUT")
        assert off["enabled"] is False
        assert off["template_id"] is None

        # Telegram /daily off, daily_toggle:off, and /daily 02:00–08:00 (en-dash) also succeed and keep TZ!
        tpl2 = send(
            c,
            "/api/v1/templates",
            {"name": "temp2", "kind": "clean", "parameters": {}},
        )
        send(
            c,
            SCHED,
            {**base, "enabled": True, "template_id": tpl2["id"]},
            method="PUT",
        )
        send(c, f"/api/v1/templates/{tpl2['id']}", method="DELETE")
        bot = c.app.state.bot
        text, _ = bot.process(message(1, "/daily off"))
        assert "已关闭" in text
        assert c.get(SCHED).json()["template_id"] is None

        send(
            c,
            SCHED,
            {
                **base,
                "enabled": True,
                "template_id": None,
                "policy": Policy(priority=[{"gpu": "G4"}]).model_dump(mode="json"),
            },
            method="PUT",
        )
        text, _ = bot.process(message(2, "/daily 02:00–08:00 g4"))
        assert "已开启" in text and "America/New_York" in text
        assert c.get(SCHED).json()["timezone"] == "America/New_York"

    # Read-only Colab mode with dangling template_id in DB can still close via Telegram.
    key_file = tmp_path / "ro-dangling.key"
    key_file.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("PILOT_KEY_FILE", str(key_file))
    monkeypatch.delenv("PILOT_COLAB_ALLOW_ALLOCATE", raising=False)
    fake_google(monkeypatch)
    with TestClient(
        create_app(
            TOKEN,
            mode="colab",
            data_dir=subdir(tmp_path, "ro-dangling"),
            run_worker=False,
        ),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as c:
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        with c.app.state.db.transaction(True) as store:
            store.save(
                auto_schedule.AutoScheduleState(
                    enabled=True,
                    timezone="UTC",
                    start_time="02:00",
                    end_time="08:00",
                    template_id="deleted-tpl",
                )
            )
        text, _ = c.app.state.bot.process(message(1, "", callback="daily_toggle:off"))
        assert "已关闭" in text
        after = c.get(SCHED).json()
        assert after["enabled"] is False
        assert after["template_id"] is None


def test_nonblockers_logout_race_low_balance_dedup_and_429_floor(tmp_path, monkeypatch):
    clock = make_clock(monkeypatch, datetime(2026, 12, 22, 2, 10, tzinfo=UTC))
    base = {
        "enabled": True,
        "timezone": "UTC",
        "start_time": "02:00",
        "end_time": "04:00",
        "weekdays": [1, 2, 3, 4, 5, 6, 7],
    }

    # NB-2: logout during access.read() skips with skipped_no_account, zero tasks created.
    fake_live_google(monkeypatch, balance=100.0)
    with live_alloc_client(subdir(tmp_path, "logout-race"), monkeypatch) as c:
        acct = authorize(c)
        send(c, SCHED, base, method="PUT")
        orig_read = c.app.state.bot.access.read

        def logout_mid_read():
            res = orig_read()
            with c.app.state.db.transaction(True) as store:
                store.sql("DELETE FROM records WHERE kind='Vault' AND id=:id", id=acct)
            return res

        monkeypatch.setattr(c.app.state.bot.access, "read", logout_mid_read)
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert c.get(SCHED).json()["last_outcome"] == "skipped_no_account"
        assert c.get("/api/v1/dashboard").json()["task"] is None

    # NB-4: low balance emits account.low_balance once (deduped via access.alert).
    fake_live_google(monkeypatch, balance=10.0)
    with live_alloc_client(subdir(tmp_path, "low-bal"), monkeypatch) as c:
        authorize(c)
        send(c, SCHED, base, method="PUT")
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert c.get(SCHED).json()["last_outcome"] == "skipped_blocked"
        assert count_events(c, "account.low_balance") == 1

    # NB-3: short Retry-After (2s) on 429 still enforces 60-second backoff floor.
    fake_live_google(monkeypatch, balance=100.0)
    with live_alloc_client(subdir(tmp_path, "short-429"), monkeypatch) as c:
        acct = authorize(c)
        send(c, SCHED, base, method="PUT")
        with c.app.state.db.transaction(True) as store:
            store.defer(acct, 2)
        asyncio.run(c.app.state.bot.access.runtime.tick())
        with c.app.state.db.transaction() as store:
            st = auto_schedule.load(store)
            assert st.last_outcome == "skipped_error"
            assert st.next_check_at == clock[0] + timedelta(seconds=60)


def test_telegram_daily_initial_tz_tz_cmd_and_error_labels(tmp_path, monkeypatch):
    monkeypatch.delenv("PILOT_BOT_TOKEN_FILE", raising=False)
    monkeypatch.setenv("PILOT_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("PILOT_TELEGRAM_USER_ID", "123")
    monkeypatch.setenv("PILOT_TIMEZONE", "Asia/Taipei")

    assert telegram_bot.zh_error("network_error") != "network_error"
    assert telegram_bot.zh_error("quota_exceeded") != "quota_exceeded"
    assert telegram_bot.zh_error("hardware_mismatch") != "hardware_mismatch"

    with client(subdir(tmp_path, "fresh-tz")) as c:
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        bot = c.app.state.bot
        # Fresh unconfigured DB: clicking toggle on initializes PILOT_TIMEZONE (not UTC).
        text, _ = bot.process(message(1, "", callback="daily_toggle:on"))
        assert "台北时间" in text
        assert c.get(SCHED).json()["timezone"] == "Asia/Taipei"

        # Subsequent /daily 09:00-23:00 auto preserves Asia/Taipei.
        text, _ = bot.process(message(2, "/daily 09:00-23:00 auto"))
        assert "台北时间" in text and "09:00–23:00" in text
        assert c.get(SCHED).json()["timezone"] == "Asia/Taipei"

        # /daily tz preserves case and keeps enabled/window/policy.
        text, _ = bot.process(message(3, "/daily tz America/New_York"))
        assert "America/New_York" in text
        after = c.get(SCHED).json()
        assert after["timezone"] == "America/New_York"
        assert after["enabled"] is True
        assert after["start_time"] == "09:00" and after["end_time"] == "23:00"

        # Invalid zone rejected without mutating DB.
        bad, _ = bot.process(message(4, "/daily tz Invalid/Zone"))
        assert "无效" in bad
        assert c.get(SCHED).json()["timezone"] == "America/New_York"

        # Empty/overlong tz arg returns usage hint without raising.
        hint, _ = bot.process(message(5, "/daily tz"))
        assert "用法" in hint
        hint2, _ = bot.process(message(6, "/daily tz " + "A" * 65))
        assert "用法" in hint2

    # Read-only Colab mode refuses /daily tz.
    key_file = tmp_path / "ro-tz.key"
    key_file.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("PILOT_KEY_FILE", str(key_file))
    monkeypatch.delenv("PILOT_COLAB_ALLOW_ALLOCATE", raising=False)
    fake_google(monkeypatch)
    with TestClient(
        create_app(
            TOKEN, mode="colab", data_dir=subdir(tmp_path, "ro-tz"), run_worker=False
        ),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as c:
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        refused, _ = c.app.state.bot.process(message(1, "/daily tz Asia/Taipei"))
        assert "只读" in refused
        assert c.get(SCHED).json()["timezone"] == "UTC"


def test_delayed_overlap_after_tz_switch_and_non_default_env_tz(tmp_path, monkeypatch):
    monkeypatch.delenv("PILOT_BOT_TOKEN_FILE", raising=False)
    monkeypatch.setenv("PILOT_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("PILOT_TELEGRAM_USER_ID", "123")
    monkeypatch.setenv("PILOT_TIMEZONE", "America/Los_Angeles")

    # Fresh DBs with non-default PILOT_TIMEZONE: /daily on and /daily off both initialize it.
    with client(subdir(tmp_path, "env-on")) as c:
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        c.app.state.bot.process(message(1, "/daily on"))
        assert c.get(SCHED).json()["timezone"] == "America/Los_Angeles"

    with client(subdir(tmp_path, "env-off")) as c:
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        c.app.state.bot.process(message(1, "/daily off"))
        assert c.get(SCHED).json()["timezone"] == "America/Los_Angeles"

    # Delayed overlapping window after /daily tz UTC must not trigger inside consumed interval.
    clock = make_clock(monkeypatch, datetime(2026, 12, 22, 1, 1, tzinfo=UTC))
    with client(subdir(tmp_path, "overlap")) as c:
        send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "Asia/Taipei",
                "start_time": "09:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
            },
            method="PUT",
        )
        tick(c)
        first = c.get(SCHED).json()
        assert first["last_outcome"] == "triggered"
        first_tid = first["last_task_id"]
        send(c, f"{TASK}/{first_tid}/cancel")

        # Switch to UTC at 04:00 UTC (new 09:00-23:00 UTC window has not started yet).
        clock[0] = datetime(2026, 12, 22, 4, 0, tzinfo=UTC)
        upd = message(1, "/daily tz UTC")
        upd = upd.model_copy(
            update={"message": upd.message.model_copy(update={"date": clock[0]})}
        )
        c.app.state.bot.process(upd)
        assert c.get(SCHED).json()["timezone"] == "UTC"

        # 09:01 UTC and 15:01 UTC still overlap consumed [01:00Z, 15:00Z): MUST NOT trigger.
        for ts in (
            datetime(2026, 12, 22, 9, 1, tzinfo=UTC),
            datetime(2026, 12, 22, 15, 1, tzinfo=UTC),
        ):
            clock[0] = ts
            tick(c)
            assert c.get("/api/v1/dashboard").json()["task"] is None

        # Next day 2026-12-23 09:01 UTC does NOT overlap [2026-12-22T01:00Z, 15:00Z): triggers.
        clock[0] = datetime(2026, 12, 23, 9, 1, tzinfo=UTC)
        tick(c)
        nxt = c.get(SCHED).json()
        assert nxt["last_outcome"] == "triggered"
        assert nxt["last_task_id"] != first_tid


def test_p1_transient_error_preserves_consumed_window_and_p2_stale_read_error(
    tmp_path, monkeypatch
):
    # P1: [01:00Z, 15:00Z) triggered -> adjacent [15:00Z, 23:00Z) hits skipped_error ->
    # editing to overlapping [09:00Z, 23:00Z) must NOT re-trigger inside [01:00Z, 15:00Z).
    clock = make_clock(monkeypatch, datetime(2026, 12, 22, 1, 1, tzinfo=UTC))
    base = {
        "enabled": True,
        "timezone": "UTC",
        "weekdays": [1, 2, 3, 4, 5, 6, 7],
    }
    with client(subdir(tmp_path, "p1")) as c:
        send(
            c, SCHED, {**base, "start_time": "01:00", "end_time": "15:00"}, method="PUT"
        )
        tick(c)
        first = c.get(SCHED).json()
        assert first["last_outcome"] == "triggered"
        send(c, f"{TASK}/{first['last_task_id']}/cancel")

        clock[0] = datetime(2026, 12, 22, 15, 1, tzinfo=UTC)
        send(
            c, SCHED, {**base, "start_time": "15:00", "end_time": "23:00"}, method="PUT"
        )
        with c.app.state.db.transaction(True) as store:
            store.defer("mock", 60)
        tick(c)
        assert c.get(SCHED).json()["last_outcome"] == "skipped_error"

        clock[0] = datetime(2026, 12, 22, 15, 2, tzinfo=UTC)
        send(
            c, SCHED, {**base, "start_time": "09:00", "end_time": "23:00"}, method="PUT"
        )
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

    # P2: stale read error from [09:00Z, 10:00Z) must NOT back off newly saved [08:00Z, 09:02Z).
    fake_live_google(monkeypatch, balance=100.0)
    clock[0] = datetime(2026, 12, 22, 9, 1, tzinfo=UTC)
    with live_alloc_client(subdir(tmp_path, "p2"), monkeypatch) as c:
        authorize(c)
        send(
            c, SCHED, {**base, "start_time": "09:00", "end_time": "10:00"}, method="PUT"
        )
        orig_read = c.app.state.bot.access.read
        calls = 0

        def stale_fail_read():
            nonlocal calls
            calls += 1
            if calls == 1:
                with c.app.state.db.transaction(True) as store:
                    auto_schedule.save_input(
                        store,
                        AutoScheduleInput(
                            enabled=True,
                            timezone="UTC",
                            start_time="08:00",
                            end_time="09:02",
                            weekdays=[1, 2, 3, 4, 5, 6, 7],
                        ),
                        at=clock[0],
                    )
                raise Problem("network_error", 503)
            return orig_read()

        monkeypatch.setattr(c.app.state.bot.access, "read", stale_fail_read)
        asyncio.run(c.app.state.bot.access.runtime.tick())
        with c.app.state.db.transaction() as store:
            st = auto_schedule.load(store)
            assert st.next_check_at is None
            assert st.last_outcome is None
        asyncio.run(c.app.state.bot.access.runtime.tick())
        assert calls == 2
        view = c.get(SCHED).json()
        assert view["last_outcome"] == "triggered"
        assert c.get(f"{TASK}/{view['last_task_id']}").json()["deadline"] == (
            "2026-12-22T09:02:00Z"
        )


def test_p1_legacy_row_upgrade_preserves_consumed_window(tmp_path, monkeypatch):
    # Pre-upgrade row without consumed_window_key: [01:00Z, 15:00Z) triggered, schedule moved to [15:00Z, 23:00Z).
    clock = make_clock(monkeypatch, datetime(2026, 12, 22, 15, 1, tzinfo=UTC))
    with client(subdir(tmp_path, "legacy-p1")) as c:
        legacy = json.dumps(
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "15:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": None,
                "template_id": None,
                "last_window_key": "2026-12-22T01:00Z/2026-12-22T15:00Z",
                "last_triggered_at": "2026-12-22T01:01:00Z",
                "last_task_id": "legacy-task",
                "last_checked_at": "2026-12-22T01:01:00Z",
                "last_outcome": "triggered",
                "last_error": None,
                "next_check_at": None,
                "updated_at": "2026-12-22T04:00:00Z",
            }
        )
        with c.app.state.db.transaction(True) as store:
            store.sql(
                "INSERT INTO records(kind,id,slot,payload) VALUES('AutoScheduleState','settings',NULL,:payload)",
                payload=legacy,
            )
            store.defer("mock", 60)

        # First post-upgrade tick hits skipped_error; must backfill consumed_window_key before overwriting last_outcome.
        tick(c)
        assert c.get(SCHED).json()["last_outcome"] == "skipped_error"
        with c.app.state.db.transaction() as store:
            assert (
                auto_schedule.load(store).consumed_window_key
                == "2026-12-22T01:00Z/2026-12-22T15:00Z"
            )

        # Editing to overlapping [09:00Z, 23:00Z) must NOT trigger a second task.
        clock[0] = datetime(2026, 12, 22, 15, 2, tzinfo=UTC)
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "09:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
            },
            method="PUT",
        )
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None


def test_pre_upgrade_skipped_error_and_post_upgrade_blocked_recovery(
    tmp_path, monkeypatch
):
    # Pre-upgrade row: [01:00Z, 15:00Z) triggered, then adjacent window hit skipped_error before upgrade.
    clock = make_clock(monkeypatch, datetime(2026, 12, 22, 15, 2, tzinfo=UTC))
    with client(subdir(tmp_path, "pre-upgrade-err")) as c:
        legacy = json.dumps(
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "15:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": None,
                "template_id": None,
                "last_window_key": "2026-12-22T01:00Z/2026-12-22T15:00Z",
                "last_triggered_at": "2026-12-22T01:01:00Z",
                "last_task_id": "legacy-task",
                "last_checked_at": "2026-12-22T15:01:00Z",
                "last_outcome": "skipped_error",
                "last_error": "rate_limited",
                "next_check_at": None,
                "updated_at": "2026-12-22T15:00:00Z",
            }
        )
        with c.app.state.db.transaction(True) as store:
            store.save(
                Task(
                    id="legacy-task",
                    account_id="mock",
                    policy=Policy(),
                    template_id=None,
                    status="cancelled",
                    created_at=datetime(2026, 12, 22, 1, 1, tzinfo=UTC),
                    deadline=datetime(2026, 12, 22, 15, 0, tzinfo=UTC),
                    next_attempt_at=None,
                    attempts=1,
                    current_gpu="G4",
                    session_id=None,
                    error=None,
                    finished_at=datetime(2026, 12, 22, 1, 2, tzinfo=UTC),
                )
            )
            store.sql(
                "INSERT INTO records(kind,id,slot,payload) VALUES('AutoScheduleState','settings',NULL,:payload)",
                payload=legacy,
            )
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "09:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
            },
            method="PUT",
        )
        with c.app.state.db.transaction() as store:
            assert (
                auto_schedule.load(store).consumed_window_key
                == "2026-12-22T01:01:00+00:00/2026-12-22T15:00:00+00:00"
            )
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None

    # Post-upgrade row: skipped_blocked on [01:00Z, 15:00Z) -> skipped_error on [15:00Z, 23:00Z) ->
    # fixing policy & setting [09:00Z, 23:00Z) MUST still trigger (not falsely treated as consumed).
    clock[0] = datetime(2026, 12, 22, 1, 1, tzinfo=UTC)
    with client(subdir(tmp_path, "post-upgrade-blocked")) as c:
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "01:00",
                "end_time": "15:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": {"priority": [{"gpu": "G4"}], "max_cu_per_hour": 5},
            },
            method="PUT",
        )
        tick(c)
        assert c.get(SCHED).json()["last_outcome"] == "skipped_blocked"

        clock[0] = datetime(2026, 12, 22, 15, 1, tzinfo=UTC)
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "15:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": {"priority": [{"gpu": "G4"}], "max_cu_per_hour": 20},
            },
            method="PUT",
        )
        with c.app.state.db.transaction(True) as store:
            store.defer("mock", 60)
        tick(c)
        assert c.get(SCHED).json()["last_outcome"] == "skipped_error"
        with c.app.state.db.transaction() as store:
            assert auto_schedule.load(store).consumed_window_key == ""

        clock[0] = datetime(2026, 12, 22, 15, 2, tzinfo=UTC)
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "09:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": {"priority": [{"gpu": "G4"}], "max_cu_per_hour": 20},
            },
            method="PUT",
        )
        tick(c)
        assert c.get(SCHED).json()["last_outcome"] == "triggered"


def test_pre_upgrade_blocked_then_error_not_falsely_consumed(tmp_path, monkeypatch):
    # Pre-upgrade row: [01:00Z, 15:00Z) hit skipped_blocked (never triggered), then next window hit skipped_error.
    make_clock(monkeypatch, datetime(2026, 12, 22, 15, 2, tzinfo=UTC))
    with client(subdir(tmp_path, "legacy-blocked-err")) as c:
        legacy = json.dumps(
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "15:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": None,
                "template_id": None,
                "last_window_key": "2026-12-22T01:00Z/2026-12-22T15:00Z",
                "last_triggered_at": None,
                "last_task_id": None,
                "last_checked_at": "2026-12-22T15:01:00Z",
                "last_outcome": "skipped_error",
                "last_error": "rate_limited",
                "next_check_at": None,
                "updated_at": "2026-12-22T15:00:00Z",
            }
        )
        with c.app.state.db.transaction(True) as store:
            store.sql(
                "INSERT INTO records(kind,id,slot,payload) VALUES('AutoScheduleState','settings',NULL,:payload)",
                payload=legacy,
            )
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "09:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
            },
            method="PUT",
        )
        with c.app.state.db.transaction() as store:
            assert auto_schedule.load(store).consumed_window_key == ""
        tick(c)
        assert c.get(SCHED).json()["last_outcome"] == "triggered"
        assert c.get("/api/v1/dashboard").json()["task"] is not None


def _save_legacy_task(store, task_id, created_at, deadline):
    store.save(
        Task(
            id=task_id,
            account_id="mock",
            policy=Policy(),
            template_id=None,
            status="cancelled",
            created_at=created_at,
            deadline=deadline,
            next_attempt_at=None,
            attempts=1,
            current_gpu="G4",
            session_id=None,
            error=None,
            finished_at=created_at + timedelta(minutes=1),
        )
    )


def test_pre_upgrade_round6_task_bounds_no_false_block_or_duplicate(
    tmp_path, monkeypatch
):
    # P2 #1: 01:00-15:00 triggered (task 01:01Z..15:00Z), then 00:00-23:00 hit skipped_blocked,
    # then skipped_error -> upgrading & setting non-overlapping [15:00Z, 23:00Z) MUST trigger.
    make_clock(monkeypatch, datetime(2026, 12, 22, 15, 2, tzinfo=UTC))
    with client(subdir(tmp_path, "legacy-no-false-block")) as c:
        legacy = json.dumps(
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "00:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": None,
                "template_id": None,
                "last_window_key": "2026-12-22T00:00Z/2026-12-22T23:00Z",
                "last_triggered_at": "2026-12-22T01:01:00Z",
                "last_task_id": "legacy-task",
                "last_checked_at": "2026-12-22T15:01:00Z",
                "last_outcome": "skipped_error",
                "last_error": "rate_limited",
                "next_check_at": None,
                "updated_at": "2026-12-22T15:00:00Z",
            }
        )
        with c.app.state.db.transaction(True) as store:
            _save_legacy_task(
                store,
                "legacy-task",
                datetime(2026, 12, 22, 1, 1, tzinfo=UTC),
                datetime(2026, 12, 22, 15, 0, tzinfo=UTC),
            )
            store.sql(
                "INSERT INTO records(kind,id,slot,payload) VALUES('AutoScheduleState','settings',NULL,:payload)",
                payload=legacy,
            )
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "15:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
            },
            method="PUT",
        )
        tick(c)
        assert c.get(SCHED).json()["last_outcome"] == "triggered"
        assert c.get("/api/v1/dashboard").json()["task"] is not None

    # P2 #2: 01:00-15:00 triggered (task 01:01Z..15:00Z), old master rewrote last_window_key to 03:00-15:00,
    # then skipped_error -> upgrading & editing to overlapping [09:00Z, 23:00Z) MUST NOT duplicate.
    with client(subdir(tmp_path, "legacy-rewritten-key")) as c:
        legacy = json.dumps(
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "03:00",
                "end_time": "15:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
                "policy": None,
                "template_id": None,
                "last_window_key": "2026-12-22T03:00Z/2026-12-22T15:00Z",
                "last_triggered_at": "2026-12-22T01:01:00Z",
                "last_task_id": "legacy-task",
                "last_checked_at": "2026-12-22T15:01:00Z",
                "last_outcome": "skipped_error",
                "last_error": "rate_limited",
                "next_check_at": None,
                "updated_at": "2026-12-22T15:00:00Z",
            }
        )
        with c.app.state.db.transaction(True) as store:
            _save_legacy_task(
                store,
                "legacy-task",
                datetime(2026, 12, 22, 1, 1, tzinfo=UTC),
                datetime(2026, 12, 22, 15, 0, tzinfo=UTC),
            )
            store.sql(
                "INSERT INTO records(kind,id,slot,payload) VALUES('AutoScheduleState','settings',NULL,:payload)",
                payload=legacy,
            )
        send(
            c,
            SCHED,
            {
                "enabled": True,
                "timezone": "UTC",
                "start_time": "09:00",
                "end_time": "23:00",
                "weekdays": [1, 2, 3, 4, 5, 6, 7],
            },
            method="PUT",
        )
        tick(c)
        assert c.get("/api/v1/dashboard").json()["task"] is None
