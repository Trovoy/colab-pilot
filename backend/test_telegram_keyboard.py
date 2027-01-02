import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.types import ForceReply, InlineKeyboardMarkup, ReplyKeyboardMarkup

import telegram_bot
from test_colab_live import authorize, fake_live_google, live_alloc_client
from test_integrations import client, live_client, message


def _enable(c):
    service = c.app.state.bot
    with c.app.state.db.transaction(True) as store:
        cfg = telegram_bot.state(store)
        cfg.enabled = True
        store.save(cfg)
    service.user = 123
    return service


def test_quick_keyboard_buttons_parse_and_respect_auth_checks():
    assert telegram_bot.parse(message(1, "📊 状态"), 123) == ("status", "", None)
    assert telegram_bot.parse(message(2, "💰 余额"), 123) == ("balance", "", None)
    assert telegram_bot.parse(message(3, "🗓 每日开抢"), 123) == ("daily", "", None)
    assert telegram_bot.parse(message(4, "⚡ 自动抢卡"), 123) == ("auto", "", None)
    assert telegram_bot.parse(message(5, "🎯 抢 G4"), 123) == ("g4", "", None)
    assert telegram_bot.parse(message(6, "🔥 抢 H100"), 123) == ("h100", "", None)
    assert telegram_bot.parse(message(7, "💎 抢 A100"), 123) == ("a100", "", None)
    assert telegram_bot.parse(message(8, "🛑 取消排队"), 123) == ("cancel", "", None)
    assert telegram_bot.parse(message(9, "⏹ 释放实例"), 123) == ("stop", "", None)
    assert telegram_bot.parse(message(10, "⏱ 延长10分"), 123) == ("extend", "10", None)
    assert telegram_bot.parse(message(11, "📖 帮助"), 123) == ("help", "", None)

    # Unauthorized user, non-private chat, or stale message must still be rejected.
    assert telegram_bot.parse(message(12, "⚡ 自动抢卡", user=999), 123) is None
    assert telegram_bot.parse(message(13, "⚡ 自动抢卡", chat="group"), 123) is None
    assert telegram_bot.parse(message(14, "⚡ 自动抢卡", age=300), 123) is None


def test_every_keyboard_row_label_is_mapped():
    for rows in (telegram_bot.LIVE_KEYBOARD_ROWS, telegram_bot.READONLY_KEYBOARD_ROWS):
        for row in rows:
            for label in row:
                assert label in telegram_bot.QUICK_KEYBOARD_ACTIONS


def test_respond_attaches_persistent_keyboard_without_overriding_inline_or_force_reply(
    tmp_path,
):
    async def exercise(service):
        api = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=10)),
            answer_callback_query=AsyncMock(),
            delete_messages=AsyncMock(),
        )
        pending = set()

        # Regular text reply without inline keyboard gets persistent ReplyKeyboardMarkup.
        upd_help = message(1, "📖 帮助")
        await service.respond(api, upd_help, service.process(upd_help), pending)
        markup = api.send_message.await_args.kwargs["reply_markup"]
        assert isinstance(markup, ReplyKeyboardMarkup)
        assert markup.is_persistent is True
        assert markup.resize_keyboard is True
        labels = [btn.text for row in markup.keyboard for btn in row]
        assert "⚡ 自动抢卡" in labels and "📊 状态" in labels

        # Daily card returns InlineKeyboardMarkup and must NOT be replaced.
        upd_daily = message(2, "🗓 每日开抢")
        await service.respond(api, upd_daily, service.process(upd_daily), pending)
        assert isinstance(
            api.send_message.await_args.kwargs["reply_markup"], InlineKeyboardMarkup
        )

        # Trigger a task and verify ForceReply is preserved on custom wait prompt.
        upd_g4 = message(3, "🎯 抢 G4")
        await service.respond(api, upd_g4, service.process(upd_g4), pending)
        assert isinstance(
            api.send_message.await_args.kwargs["reply_markup"], ReplyKeyboardMarkup
        )
        with c.app.state.db.transaction() as store:
            task_id = store.active(telegram_bot.Task).id
        upd_custom = message(4, "", callback=f"wait_custom:{task_id}")
        await service.respond(api, upd_custom, service.process(upd_custom), pending)
        assert isinstance(
            api.send_message.await_args.kwargs["reply_markup"], ForceReply
        )

        # Temporary WaitUpdated reply must not attach reply keyboard.
        upd_wait = message(5, "/wait 3h")
        await service.respond(api, upd_wait, service.process(upd_wait), pending)
        assert api.send_message.await_args.kwargs["reply_markup"] is None
        for job in list(pending):
            job.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    with client(tmp_path) as c:
        service = _enable(c)
        asyncio.run(exercise(service))


def test_readonly_colab_mode_uses_readonly_keyboard_and_blocks_allocate_buttons(
    tmp_path, monkeypatch
):
    with live_client(tmp_path, monkeypatch) as c:
        service = _enable(c)
        kb = service.reply_keyboard()
        assert isinstance(kb, ReplyKeyboardMarkup)
        assert kb.is_persistent is True
        labels = [btn.text for row in kb.keyboard for btn in row]
        assert labels == ["📊 状态", "💰 余额", "📖 帮助"]

        refused, inline = service.process(message(1, "⚡ 自动抢卡"))
        assert "只读模式" in refused
        assert inline is None


def test_live_colab_mode_quick_buttons_schedule_and_cancel(tmp_path, monkeypatch):
    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        service = _enable(c)
        kb = service.reply_keyboard()
        labels = [btn.text for row in kb.keyboard for btn in row]
        assert "⚡ 自动抢卡" in labels and "🛑 取消排队" in labels

        created_text, _ = service.process(message(1, "⚡ 自动抢卡"))
        assert "已提交抢卡任务" in created_text
        cancelled_text, _ = service.process(message(2, "🛑 取消排队"))
        assert "已取消" in cancelled_text


def test_start_and_help_still_enable_keyboard_when_session_is_active(
    tmp_path, monkeypatch
):
    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        service = _enable(c)
        runtime = c.app.state.bot.access.runtime
        service.process(message(1, "🎯 抢 G4"))
        asyncio.run(runtime.tick())

        api = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=20)),
            answer_callback_query=AsyncMock(),
            delete_messages=AsyncMock(),
        )
        pending = set()
        upd_start = message(2, "/start")
        result = service.process(upd_start)
        assert isinstance(result[1], InlineKeyboardMarkup)
        asyncio.run(service.respond(api, upd_start, result, pending))

        assert api.send_message.await_count == 2
        first_markup = api.send_message.await_args_list[0].kwargs["reply_markup"]
        second_markup = api.send_message.await_args_list[1].kwargs["reply_markup"]
        assert isinstance(first_markup, InlineKeyboardMarkup)
        assert isinstance(second_markup, ReplyKeyboardMarkup)
        assert second_markup.is_persistent is True


def test_help_near_120s_boundary_still_sends_keyboard_after_slow_main_reply(
    tmp_path, monkeypatch
):
    from datetime import timedelta

    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        service = _enable(c)
        runtime = c.app.state.bot.access.runtime
        service.process(message(1, "🎯 抢 G4"))
        asyncio.run(runtime.tick())

        upd_help = message(2, "/help", age=119)
        result = service.process(upd_help)
        assert isinstance(result[1], InlineKeyboardMarkup)

        # Simulate the first send_message taking 5s so the message is now >120s old.
        base_now = telegram_bot.now()
        clock = {"t": base_now}
        monkeypatch.setattr(telegram_bot, "now", lambda: clock["t"])

        async def slow_send(*args, **kwargs):
            clock["t"] = base_now + timedelta(seconds=5)
            return SimpleNamespace(message_id=21)

        api = SimpleNamespace(
            send_message=AsyncMock(side_effect=slow_send),
            answer_callback_query=AsyncMock(),
            delete_messages=AsyncMock(),
        )
        asyncio.run(service.respond(api, upd_help, result, set()))
        assert api.send_message.await_count == 2
        assert isinstance(
            api.send_message.await_args_list[1].kwargs["reply_markup"],
            ReplyKeyboardMarkup,
        )


def test_a100_40g_and_80g_buttons_commands_and_daily(tmp_path, monkeypatch):
    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        service = _enable(c)

        assert telegram_bot.parse(message(1, "💎 A100 40G+"), 123) == (
            "a100",
            "40g",
            None,
        )
        assert telegram_bot.parse(message(2, "💎 A100 80G"), 123) == (
            "a100",
            "80g",
            None,
        )

        # Quick button: A100 40G+ sets min_vram_mib=40000 and formats as A100 40G+.
        text_40, _ = service.process(message(3, "💎 A100 40G+"))
        assert "A100 40G+" in text_40
        with c.app.state.db.transaction() as store:
            task = store.active(telegram_bot.Task)
            assert task.policy.priority[0].gpu == "A100"
            assert task.policy.priority[0].min_vram_mib == 40000
        service.process(message(4, "🛑 取消排队"))

        # Slash command with tier + duration: /a100 40g 6h
        text_40_6h, _ = service.process(message(5, "/a100 40g 6h"))
        assert "A100 40G+" in text_40_6h
        with c.app.state.db.transaction() as store:
            task = store.active(telegram_bot.Task)
            assert task.policy.priority[0].min_vram_mib == 40000
            assert task.policy.max_wait_seconds == 6 * 3600
        service.process(message(6, "🛑 取消排队"))

        # Daily schedule with A100 40G+ and invalid non-A100 tier rejection.
        daily_40, _ = service.process(message(7, "/daily 09:00-23:00 a100 40g"))
        assert "A100 40G+" in daily_40
        with c.app.state.db.transaction() as store:
            saved = telegram_bot.auto_schedule.load(store)
            assert saved.policy.priority[0].gpu == "A100"
            assert saved.policy.priority[0].min_vram_mib == 40000

        bad_daily, _ = service.process(message(8, "/daily 09:00-23:00 g4 40g"))
        assert "用法：" in bad_daily


def test_live_status_shows_cross_day_expiry_and_unclaimed_deadline(
    tmp_path, monkeypatch
):
    from datetime import UTC, datetime

    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        service = _enable(c)
        runtime = c.app.state.bot.access.runtime
        service.process(message(1, "🎯 抢 G4"))
        asyncio.run(runtime.tick())

        # Fixed clock: 2027-01-02 09:18:20Z (17:18 Taipei); stop_at = 2027-01-02 16:03:20Z (01-03 00:03 Taipei)
        fixed_now = datetime(2027, 1, 2, 9, 18, 20, tzinfo=UTC)
        claim_by = datetime(2027, 1, 2, 9, 28, 20, tzinfo=UTC)
        stop_at = datetime(2027, 1, 2, 16, 3, 20, tzinfo=UTC)
        monkeypatch.setattr(telegram_bot, "now", lambda: fixed_now)

        def timed_msg(uid, text):
            upd = message(uid, text)
            return upd.model_copy(
                update={"message": upd.message.model_copy(update={"date": fixed_now})}
            )

        with c.app.state.db.transaction(True) as store:
            sess = store.active(telegram_bot.Session)
            sess.claim_by = claim_by
            sess.stop_at = stop_at
            sess.watchdog = "failed"
            store.save(sess, True)

        # Unclaimed session shows both claim_by and stop_at with cross-day date + timezone + watchdog warning.
        status_unclaimed, _ = service.process(timed_msg(2, "/status"))
        assert "接管截止" in status_unclaimed
        assert "01-02 17:28" in status_unclaimed
        assert "剩余 10m" in status_unclaimed
        assert "到期时间" in status_unclaimed
        assert "01-03 00:03" in status_unclaimed
        assert "台北时间 · 剩余 6h 45m" in status_unclaimed
        assert "看门狗未确认更新" in status_unclaimed

        # Active session shows stop_at + remaining duration on both /status and /balance.
        with c.app.state.db.transaction(True) as store:
            sess = store.active(telegram_bot.Session)
            sess.status = "active"
            sess.claim_by = None
            sess.watchdog = "armed"
            store.save(sess, True)

        for uid, cmd in ((3, "/status"), (4, "/balance")):
            card, _ = service.process(timed_msg(uid, cmd))
            assert "接管截止" not in card
            assert (
                "⏰ <b>到期时间</b>：<code>01-03 00:03</code>（台北时间 · 剩余 6h 45m）"
                in card
            )
            assert "看门狗未确认更新" not in card


def test_live_extend_is_fixed_10_minutes_and_shows_full_date_and_tz(
    tmp_path, monkeypatch
):
    from datetime import timedelta

    fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        service = _enable(c)
        runtime = c.app.state.bot.access.runtime
        service.process(message(1, "🎯 抢 G4"))
        asyncio.run(runtime.tick())

        with c.app.state.db.transaction() as store:
            sid = store.active(telegram_bot.Session).id

        # Claim session first; verify full date + tz in claim reply.
        claim_text, _ = service.process(message(2, "", callback=f"claim:{sid}"))
        assert "到期时间" in claim_text
        assert "台北时间" in claim_text

        with c.app.state.db.transaction() as store:
            before_stop = store.active(telegram_bot.Session).stop_at

        # Invalid custom durations must be rejected without calling manage().
        called = []
        orig_manage = runtime.manage

        def spy_manage(*args, **kwargs):
            called.append(args)
            return orig_manage(*args, **kwargs)

        monkeypatch.setattr(runtime, "manage", spy_manage)

        for uid, bad in (
            (3, "/extend 30"),
            (4, "/extend 60"),
            (5, "/extend abc"),
            (6, "/extend 5"),
        ):
            reply, markup = service.process(message(uid, bad))
            assert reply == telegram_bot.EXTEND_FIXED_HINT
            assert markup is None
        assert called == []

        with c.app.state.db.transaction() as store:
            assert store.active(telegram_bot.Session).stop_at == before_stop

        # /extend, /extend 10, quick button, and inline callback all extend by exactly 10 minutes.
        expected = before_stop
        for uid, upd in (
            (7, message(7, "/extend")),
            (8, message(8, "/extend 10")),
            (9, message(9, "⏱ 延长10分")),
            (10, message(10, "", callback=f"extend:{sid}")),
        ):
            reply, _ = service.process(upd)
            expected = expected + timedelta(minutes=10)
            with c.app.state.db.transaction() as store:
                actual = store.active(telegram_bot.Session).stop_at
            assert actual == expected
            expected_str = actual.astimezone(
                telegram_bot.configured_timezone()[0]
            ).strftime("%m-%d %H:%M")
            assert f"<code>{expected_str}</code>" in reply
            assert "台北时间" in reply
        assert len(called) == 4
        assert "固定延长" in telegram_bot.COMMANDS
        assert "固定延长" in telegram_bot.COLAB_LIVE_COMMANDS
        extend_cmd = next(c for c in telegram_bot.BOT_MENU if c.command == "extend")
        assert "固定延长" in extend_cmd.description
