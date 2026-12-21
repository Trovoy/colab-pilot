from datetime import UTC, datetime, timedelta

import pytest
from aiogram.types import ForceReply

from models import Gpu, Task
from telegram_bot import BOT_MENU, format_task_progress, wait_value
from test_colab_live import fake_live_google, live_alloc_client
from test_integrations import authorize, message
from test_runtime import client, send


def enable(c):
    send(c, "/api/v1/telegram", {"enabled": True}, method="PUT")
    return c.app.state.bot


def active(c):
    with c.app.state.db.transaction() as store:
        return store.active(Task)


@pytest.fixture
def config(monkeypatch):
    monkeypatch.delenv("PILOT_BOT_TOKEN_FILE", raising=False)
    monkeypatch.setenv("PILOT_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("PILOT_TELEGRAM_USER_ID", "123")


def test_rollover(monkeypatch):
    at = datetime(2026, 12, 31, 15, 59, tzinfo=UTC)
    assert wait_value("08:00", at)[1] == datetime(2027, 1, 1, tzinfo=UTC)
    assert wait_value("23:59", at)[1] == at + timedelta(days=1)
    assert wait_value("30m", at)[0] == 1800

    monkeypatch.setenv("PILOT_TIMEZONE", "America/New_York")
    # 2026-12-31 15:59 UTC is 10:59 EST; next 12:00 EST is 17:00 UTC same day
    assert wait_value("12:00", at)[1] == datetime(2026, 12, 31, 17, 0, tzinfo=UTC)
    monkeypatch.setenv("PILOT_TIMEZONE", "invalid/zone")
    # Invalid timezone safely falls back to Asia/Taipei
    assert wait_value("08:00", at)[1] == datetime(2027, 1, 1, tzinfo=UTC)


def test_buttons_and_resume(tmp_path, config):
    with client(tmp_path) as c:
        bot = enable(c)
        bot.process(message(1, "/g4 12h"))
        t = active(c)
        assert t.deadline - t.created_at == timedelta(hours=12)
        text, kb = format_task_progress(t, "[模拟]")
        assert "台北" in text
        row = kb.inline_keyboard[0]
        for i in [0, 1]:
            update = message(2 + i, "", age=7200, callback=row[i].callback_data)
            bot.process(update)
            assert bot.process(update) is None
        assert active(c).deadline == t.deadline + timedelta(hours=4)
        bot.process(message(4, "/wait 3h"))
        assert active(c).deadline == t.deadline + timedelta(hours=7)
        prompt, markup = bot.process(message(5, "", callback=row[2].callback_data))
        assert isinstance(markup, ForceReply)
        reply = message(6, "08:00")
        parent = message(5, prompt).message
        parent = parent.model_copy(
            update={"from_user": parent.from_user.model_copy(update={"is_bot": True})}
        )
        reply = reply.model_copy(
            update={
                "message": reply.message.model_copy(update={"reply_to_message": parent})
            }
        )
        bot.process(reply)
        final = active(c)
        assert (
            final.deadline.hour == final.deadline.minute == final.deadline.second == 0
        )
        assert final.next_attempt_at == t.next_attempt_at
        bot.process(message(7, "", callback="wait1:other"))
        assert active(c).deadline == final.deadline
    with client(tmp_path) as c:
        assert active(c).deadline == final.deadline


@pytest.mark.parametrize("gpu", list(Gpu))
def test_gpu_command(tmp_path, monkeypatch, config, gpu):
    fake = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        bot = enable(c)
        assert gpu.value.lower() in {item.command for item in BOT_MENU}
        bot.process(message(1, f"/{gpu.value} 0m"))
        assert not active(c)
        bot.process(message(2, f"/{gpu.value} 30m"))
        task = active(c)
        assert [choice.gpu for choice in task.policy.priority] == [gpu]
        assert task.policy.max_wait_seconds == 1800
        assert fake["assigned"] == []


def test_live_path(tmp_path, monkeypatch, config):
    fake = fake_live_google(monkeypatch)
    with live_alloc_client(tmp_path, monkeypatch) as c:
        authorize(c)
        bot = enable(c)
        for i, arg in enumerate(["25:00", "0h", "3", "-3m", "1h typo"], 1):
            bot.process(message(i, "/auto " + arg))
            assert not active(c)
        bot.process(message(6, "/a100 6h"))
        task = active(c)
        assert task.deadline - task.created_at == timedelta(hours=6)
        bot.process(message(7, "/wait 3h"))
        assert active(c).deadline == task.deadline + timedelta(hours=3)
        bot.process(message(8, "/cancel"))
        bot.process(message(9, "/auto 08:00"))
        assert (
            active(c).deadline.hour
            == active(c).deadline.minute
            == active(c).deadline.second
            == 0
        )
        assert fake["assigned"] == []


def test_clear_wait_messages(tmp_path, config, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    async def exercise(service):
        api = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=42)),
            answer_callback_query=AsyncMock(),
            delete_messages=AsyncMock(),
        )
        pending = set()
        update = message(2, "/wait 12:00")
        await service.respond(api, update, service.process(update), pending)
        await asyncio.gather(*pending)
        api.delete_messages.assert_awaited_once_with(chat_id=123, message_ids=[2, 42])
        task = active(c)
        click = message(3, "", callback=f"wait1:{task.id}")
        await service.respond(api, click, service.process(click), pending)
        api.answer_callback_query.assert_awaited_once()
        api.send_message.assert_awaited_once()
        bad = message(4, "/wait 26:00")
        await service.respond(api, bad, service.process(bad), pending)
        assert not pending
        assert api.send_message.await_count == 2

    with client(tmp_path) as c:
        service = enable(c)
        service.process(message(1, "/g4"))
        monkeypatch.setattr("telegram_bot.asyncio.sleep", AsyncMock())
        asyncio.run(exercise(service))
