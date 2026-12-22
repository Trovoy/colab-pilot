import asyncio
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
from models import AutoSchedule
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
