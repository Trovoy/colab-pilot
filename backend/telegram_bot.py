import asyncio
import html
import os
import re
from datetime import timedelta
from math import ceil
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple
from uuid import uuid4

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import (
    BotCommand,
    ForceReply,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.token import validate_token
from pydantic import BaseModel, Field, ValidationError

import auto_schedule
import deployments
import runtime as rt
from analytics import resolve_timezone
from models import (
    Ack,
    AutoScheduleInput,
    Candidate,
    Extend,
    Gpu,
    Log,
    Notification,
    Schedule,
    Session,
    Task,
    Telegram,
    Template,
    Toggle,
    notifications,
)
from storage import Problem, now
from stream import batch

COMMANDS = (
    "可用指令：\n"
    "/status - 查看当前状态\n"
    "/balance - 查询 CU 余额与费率\n"
    "/t4 /l4 /g4 /h100 /a100 - 申请指定 GPU\n"
    "/auto - 按默认优先级自动申请\n"
    "/daily - 查看或设置每日自动开抢时段（如 /daily 02:00-08:00）\n"
    "/a100 6h · /auto 08:00 · /wait 3h · /wait 21:30（{tz}）\n"
    "/cancel - 取消排队中的申请\n"
    "/extend - 固定延长运行时间 10 分钟\n"
    "/stop - 释放当前实例\n"
    "/deploy - 部署默认模板\n"
    "/logs - 查看最近日志"
)

COLAB_LIVE_COMMANDS = (
    "🚀 <b>Colab Pilot · 指令手册</b>\n\n"
    "<b>📊 状态查询</b>\n"
    "• /status — 实时概览（余额、任务、实例）\n"
    "• /balance — 查询 CU 余额与费率\n\n"
    "<b>⚡ GPU 抢卡</b>\n"
    "• /auto — 按默认顺位自动抢卡\n"
    "• /t4 · /l4 · /g4 · /h100 · /a100 — 指定单卡抢占\n"
    "• /a100 40g · /a100 80g — 指定 A100 40G+ 或 80G 档位\n"
    "• /daily — 每日定时开抢（如 <code>/daily 02:00-08:00</code>）\n"
    "• /a100 6h · /g4 12h · /auto 08:00 — 指定排队时长或截止时刻\n"
    "• /wait 3h — 从原截止时间延长 3 小时\n"
    "• /wait 21:30 — 改到下一次 21:30（{tz}）\n"
    "• /cancel — 取消当前排队\n\n"
    "<b>🖥 实例控制</b>\n"
    "• /extend — 固定延长运行时间 10 分钟\n"
    "• /stop — 立即释放并停止计费"
)

COLAB_READONLY_COMMANDS = (
    "👀 <b>Colab Pilot · 只读模式</b>\n\n"
    "• /status — 查看账号与运行实例状态\n"
    "• /balance — 查询 CU 余额与实时费率"
)

GPU_COMMANDS = {gpu.value.lower(): gpu.value for gpu in Gpu}
SCHEDULE_COMMANDS = set(GPU_COMMANDS) | {"auto"}
A100_VRAM_TIERS = {"40g": 40000, "40gb": 40000, "80g": 80000, "80gb": 80000}


def split_schedule_arg(action, arg):
    text = (arg or "").strip()
    if action == "a100" and text:
        first, _, rest = text.partition(" ")
        tier = A100_VRAM_TIERS.get(first.lower())
        if tier is not None:
            return tier, rest.strip()
    return None, text


def format_candidate(candidate):
    if candidate.gpu == Gpu.A100:
        if candidate.min_vram_mib >= 80000:
            return "A100 80G"
        if candidate.min_vram_mib > 0:
            return "A100 40G+"
    return candidate.gpu.value


def select_gpu(policy, action, *, min_vram_mib=None):
    gpu = GPU_COMMANDS[action]
    candidate = next(
        (item for item in policy.priority if item.gpu == gpu), Candidate(gpu=gpu)
    )
    if min_vram_mib is not None:
        candidate = candidate.model_copy(update={"min_vram_mib": min_vram_mib})
    policy.priority = [candidate]


BOT_MENU = [
    BotCommand(command="status", description="查看当前任务与实例状态"),
    BotCommand(command="balance", description="查询 CU 余额与实时消耗速率"),
    *(
        BotCommand(command=command, description=f"申请 {gpu} GPU")
        for command, gpu in GPU_COMMANDS.items()
    ),
    BotCommand(command="auto", description="按默认优先级自动申请 GPU"),
    BotCommand(
        command="daily",
        description="查看或设置每日自动开抢时段，例如 /daily 02:00-08:00",
    ),
    BotCommand(
        command="wait", description="修改排队截止时间，例如 /wait 3h 或 /wait 08:00"
    ),
    BotCommand(command="cancel", description="取消排队中的 GPU 申请"),
    BotCommand(command="extend", description="固定延长运行时间 10 分钟"),
    BotCommand(command="stop", description="立即释放当前实例"),
    BotCommand(command="deploy", description="部署默认应用模板"),
    BotCommand(command="logs", description="查看最近日志"),
    BotCommand(command="help", description="查看指令帮助"),
]

BUTTON_LABELS = {
    "claim": "✅ 接管实例",
    "extend": "⏱ 延长 10 分钟",
    "deploy": "🚀 部署默认模板",
    "stop": "🛑 释放实例",
}

STATE_LABELS = {
    "queued": "排队中",
    "requesting": "申请中",
    "waiting": "退避等待中",
    "paused": "已暂停",
    "reconciling": "状态核对中",
    "succeeded": "已成功",
    "failed": "已失败",
    "timed_out": "已超时",
    "cancelled": "已取消",
    "unclaimed": "待接管",
    "active": "运行中",
    "releasing": "释放中",
    "released": "已释放",
    "unknown": "未知",
}

EVENT_LABELS = {
    "task.started": "⏳ <b>开始申请 GPU</b>",
    "task.succeeded": "🎉 <b>GPU 申请成功！</b>\n请及时点击下方按钮接管，超时将自动释放防扣费",
    "task.timed_out": "⌛ <b>GPU 申请超时</b>\n已达到最大等待时间，自动停止排队",
    "task.failed": "❌ <b>GPU 申请失败</b>\n请检查后台日志或账号状态",
    "deployment.started": "🚀 <b>开始部署应用</b>",
    "deployment.succeeded": "✅ <b>应用部署成功</b>\n服务已就绪，可通过私有端口转发访问",
    "deployment.failed": "❌ <b>应用部署失败</b>",
    "account.low_balance": "⚠️ <b>算力余额不足</b>\n已触及最低余额保护线",
    "account.auth_expired": "🔑 <b>Google 授权已失效</b>\n请打开 Web 后台重新登录",
    "session.stopping": "⚠️ <b>实例即将自动停止</b>\n如需继续使用请点击延长运行时间",
    "session.disconnected": "🔌 <b>实例意外断开</b>\n远端运行时已不可达",
    "session.released": "🛑 <b>实例已释放</b>\n已停止计费",
}

ERROR_LABELS = {
    "conflict": "当前存在冲突状态，请先刷新状态",
    "invalid_request": "无效指令或当前状态不支持该操作",
    "capacity_exhausted": "当前 GPU 资源不足",
    "allocation_uncertain": "申请结果待核对",
    "timeout": "等待超时",
    "low_balance": "CU 余额不足，已触发保护",
    "rate_limited": "请求触发限流，请稍后再试",
    "rate_unknown": "未获取单卡费率，已拦截最大费率限制",
    "rate_exceeded": "超出单次消费或费率上限",
    "auth_expired": "Google 授权已失效，请重新登录",
    "permission_denied": "账号权限不足",
    "ownership_unknown": "非本平台创建的实例，禁止释放或修改",
    "unsupported": "当前模式暂不支持该操作",
    "not_found": "未找到目标资源",
    "provider_unavailable": "远端服务暂不可用，请稍后重试",
    "network_error": "网络超时或请求异常，稍后自动重试",
    "quota_exceeded": "账号配额已用尽",
    "hardware_mismatch": "分配到的显卡不满足显存要求",
}

DEFAULT_TIMEZONE = "Asia/Taipei"
WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
OUTCOME_LABELS = {
    "triggered": "已触发自动抢卡",
    "skipped_busy": "已有任务或实例，本时段跳过",
    "skipped_readonly": "只读模式跳过",
    "skipped_no_account": "未绑定 Google 账号",
    "skipped_blocked": "安全检查未通过",
    "skipped_error": "临时错误，稍后重试",
}
DAILY_USAGE = (
    "用法：/daily · /daily 02:00-08:00 [auto|t4|l4|g4|h100|a100] · "
    "/daily tz Asia/Taipei · /daily on · /daily off"
)


def configured_timezone_name() -> str:
    name = (os.getenv("PILOT_TIMEZONE") or DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
    try:
        resolve_timezone(name)
    except ValueError:
        return DEFAULT_TIMEZONE
    return name


def configured_timezone():
    name = configured_timezone_name()
    tz = resolve_timezone(name)
    label = "台北时间" if name == "Asia/Taipei" else name
    return tz, label


def _daily_tz(name):
    try:
        tz = resolve_timezone(name)
    except ValueError:
        name = DEFAULT_TIMEZONE
        tz = resolve_timezone(DEFAULT_TIMEZONE)
    label = "台北时间" if name == "Asia/Taipei" else name
    return tz, label


def format_weekdays(weekdays):
    days = sorted(set(weekdays))
    if days == [1, 2, 3, 4, 5, 6, 7]:
        return "每天"
    if days == [1, 2, 3, 4, 5]:
        return "工作日"
    if days == [6, 7]:
        return "周末"
    return "、".join(WEEKDAY_NAMES[d - 1] for d in days)


def daily_buttons(enabled, *, allow_enable=True):
    if enabled:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="⏸ 关闭每日自动开抢", callback_data="daily_toggle:off"
                    )
                ]
            ]
        )
    if not allow_enable:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="▶️ 开启每日自动开抢", callback_data="daily_toggle:on"
                )
            ]
        ]
    )


def _daily_targets(view):
    if view.policy and view.policy.priority:
        return " → ".join(format_candidate(c) for c in view.policy.priority)
    return "默认顺位"


def format_daily_card(view, *, allow_enable=True):
    tz, tz_label = _daily_tz(view.timezone)
    status = "✅ 已开启" if view.enabled else "⏸ 已关闭"
    if view.enabled and view.active_now:
        status += "（当前在时段内）"
    lines = [
        "🗓 <b>Colab Pilot · 每日自动开抢</b>",
        "",
        f"🔘 <b>开关状态</b>：{status}",
        f"🕒 <b>时段规则</b>：<code>{html.escape(view.start_time)}–{html.escape(view.end_time)}</code>（{html.escape(tz_label)} · {html.escape(format_weekdays(view.weekdays))}）",
        f"🎯 <b>目标策略</b>：<code>{html.escape(_daily_targets(view))}</code>",
    ]
    if view.enabled and view.current_window_start and view.current_window_end:
        cur_s = view.current_window_start.astimezone(tz).strftime("%m-%d %H:%M")
        cur_e = view.current_window_end.astimezone(tz).strftime("%m-%d %H:%M")
        lines.append(f"⏳ <b>当前时段</b>：<code>{cur_s} – {cur_e}</code>")
    elif view.enabled and view.next_window_start and view.next_window_end:
        nxt_s = view.next_window_start.astimezone(tz).strftime("%m-%d %H:%M")
        nxt_e = view.next_window_end.astimezone(tz).strftime("%m-%d %H:%M")
        lines.append(f"⏭ <b>下次时段</b>：<code>{nxt_s} – {nxt_e}</code>")
    if view.last_outcome:
        outcome = OUTCOME_LABELS.get(view.last_outcome, view.last_outcome)
        extra = f"（{zh_error(view.last_error)}）" if view.last_error else ""
        lines.append(f"📝 <b>上次结果</b>：{html.escape(outcome + extra)}")
    if allow_enable:
        lines.extend(
            [
                "",
                "用法：<code>/daily 02:00-08:00</code> · <code>/daily 23:00-07:00 g4</code> · <code>/daily tz Asia/Taipei</code> · <code>/daily off</code> · <code>/daily on</code>",
            ]
        )
    else:
        lines.extend(["", "当前为只读模式，仅支持查看或关闭。"])
    return "\n".join(lines), daily_buttons(view.enabled, allow_enable=allow_enable)


def format_daily_summary(view):
    if not view.enabled:
        return "未开启"
    tz, tz_label = _daily_tz(view.timezone)
    base = f"{view.start_time}–{view.end_time}（{tz_label}）"
    if view.active_now:
        return base + " · 时段内"
    if view.next_window_start:
        nxt = view.next_window_start.astimezone(tz).strftime("%m-%d %H:%M")
        return f"{base} · 下次 {nxt}"
    return base


def _valid_template_id(store, template_id):
    if template_id is None:
        return None
    tpl = store.get(Template, template_id, False)
    if not tpl:
        return None
    try:
        deployments.validate(tpl)
    except Problem:
        return None
    return template_id


def handle_daily(store, action, arg, target, *, allow_enable=True):
    at = now()
    current = auto_schedule.load(store)
    if action == "daily" and not arg:
        return format_daily_card(
            auto_schedule.view(current, at), allow_enable=allow_enable
        )
    template_id = _valid_template_id(store, current.template_id)
    tz_name = (
        current.timezone
        if current.updated_at is not None
        else configured_timezone_name()
    )
    if action == "daily_toggle":
        if target not in ("on", "off"):
            return f"⚠️ {html.escape(zh_error('invalid_request'))}", None
        data = AutoScheduleInput(
            enabled=target == "on",
            timezone=tz_name,
            start_time=current.start_time,
            end_time=current.end_time,
            weekdays=current.weekdays,
            policy=current.policy.model_copy(deep=True) if current.policy else None,
            template_id=template_id,
        )
    else:
        raw_parts = arg.strip().split(None, 1)
        low = arg.strip().lower()
        if len(raw_parts) == 2 and raw_parts[0].lower() == "tz":
            tz_arg = raw_parts[1].strip()
            if not (1 <= len(tz_arg) <= 64):
                return f"⚠️ {html.escape(DAILY_USAGE)}", None
            data = AutoScheduleInput(
                enabled=current.enabled,
                timezone=tz_arg,
                start_time=current.start_time,
                end_time=current.end_time,
                weekdays=current.weekdays,
                policy=current.policy.model_copy(deep=True) if current.policy else None,
                template_id=template_id,
            )
        elif low in ("on", "off"):
            data = AutoScheduleInput(
                enabled=low == "on",
                timezone=tz_name,
                start_time=current.start_time,
                end_time=current.end_time,
                weekdays=current.weekdays,
                policy=current.policy.model_copy(deep=True) if current.policy else None,
                template_id=template_id,
            )
        else:
            match = re.fullmatch(
                r"([0-9]{1,2}):([0-9]{2})\s*[-~～–—]\s*([0-9]{1,2}):([0-9]{2})(?:\s+([a-z0-9]+)(?:\s+([a-z0-9]+))?)?",
                low,
            )
            if not match:
                return f"⚠️ {html.escape(DAILY_USAGE)}", None
            sh, sm, eh, em = map(int, match.group(1, 2, 3, 4))
            mode_arg = match.group(5)
            vram_arg = match.group(6)
            if not (
                0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59
            ) or (sh, sm) == (eh, em):
                return f"⚠️ {html.escape(DAILY_USAGE)}", None
            if vram_arg is not None and (
                mode_arg != "a100" or vram_arg not in A100_VRAM_TIERS
            ):
                return f"⚠️ {html.escape(DAILY_USAGE)}", None
            if mode_arg is None:
                policy = (
                    current.policy.model_copy(deep=True) if current.policy else None
                )
            elif mode_arg == "auto":
                policy = None
            elif mode_arg in GPU_COMMANDS:
                policy = store.settings().policy.model_copy(deep=True)
                select_gpu(
                    policy,
                    mode_arg,
                    min_vram_mib=A100_VRAM_TIERS.get(vram_arg),
                )
            else:
                return f"⚠️ {html.escape(DAILY_USAGE)}", None
            data = AutoScheduleInput(
                enabled=True,
                timezone=tz_name,
                start_time=f"{sh:02d}:{sm:02d}",
                end_time=f"{eh:02d}:{em:02d}",
                weekdays=current.weekdays,
                policy=policy,
                template_id=template_id,
            )
    try:
        updated = auto_schedule.save_input(
            store, data, allow_enable=allow_enable, at=at
        )
    except Problem as exc:
        return f"⚠️ {html.escape(zh_error(exc.code))}", None
    return format_daily_card(updated, allow_enable=allow_enable)


def wait_hint():
    _, label = configured_timezone()
    return f"请输入时长或时刻，例如 3h、30m、08:00（{label}）。时刻已过则按次日计算。"


WAIT_ACTIONS = {"wait", "wait1", "wait3", "wait_custom"}
QUEUE_STATES = {"queued", "waiting", "paused"}
FIXED_EXTEND_MINUTES = 10
EXTEND_FIXED_HINT = "⚠️ Bot 每次仅支持固定延长 10 分钟，请直接发送 /extend 或点击按钮"


def parse_fixed_extend_minutes(arg: str) -> int | None:
    text = (arg or "").strip()
    if text in ("", str(FIXED_EXTEND_MINUTES)):
        return FIXED_EXTEND_MINUTES
    return None


def format_local_moment(dt) -> tuple[str, str]:
    tz, tz_label = configured_timezone()
    return dt.astimezone(tz).strftime("%m-%d %H:%M"), tz_label


def format_remaining(dt, at=None) -> str:
    delta = int((dt - (at or now())).total_seconds())
    if delta <= 0:
        return "即将到期"
    minutes = ceil(delta / 60)
    hours, rem_min = divmod(minutes, 60)
    if hours and rem_min:
        return f"剩余 {hours}h {rem_min}m"
    if hours:
        return f"剩余 {hours}h"
    return f"剩余 {rem_min}m"


def format_session_expiry_lines(session: Session, at=None) -> list[str]:
    at = at or now()
    lines = []
    if session.status == "unclaimed" and session.claim_by:
        claim_t, tz_label = format_local_moment(session.claim_by)
        lines.append(
            f"⏳ <b>接管截止</b>：<code>{claim_t}</code>（{html.escape(tz_label)} · {format_remaining(session.claim_by, at)}）"
        )
    if session.stop_at:
        stop_t, tz_label = format_local_moment(session.stop_at)
        lines.append(
            f"⏰ <b>到期时间</b>：<code>{stop_t}</code>（{html.escape(tz_label)} · {format_remaining(session.stop_at, at)}）"
        )
    if session.watchdog == "failed":
        lines.append("⚠️ 实例内看门狗未确认更新，可能仍按原时间释放。")
    return lines


def deadline_text(task):
    tz, _ = configured_timezone()
    return task.deadline.astimezone(tz).strftime("%m-%d %H:%M:%S")


def wait_value(value, at):
    value = value.strip().lower()
    if re.fullmatch(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]", value):
        hour, minute = map(int, value.split(":"))
        tz, _ = configured_timezone()
        local = at.astimezone(tz)
        end = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if end <= local:
            end += timedelta(days=1)
        return None, end.astimezone(at.tzinfo)
    match = re.fullmatch(r"([0-9]{1,8})(h|m)", value)
    if not match or not int(match[1]):
        raise ValueError()
    seconds = int(match[1]) * (3600 if match[2] == "h" else 60)
    return seconds, None


class WaitUpdated(NamedTuple):
    text: str
    markup: None = None


def adjust_wait(store, action, arg, target):
    task = store.active(Task)
    at = now()
    if (
        not task
        or (target and target != (task.id[:12] if action == "wait" else task.id))
        or task.deadline <= at
    ):
        return "当前没有可调整的排队任务，或这张卡片已失效。", None
    if task.status not in QUEUE_STATES:
        return "任务正在申请或核对中，请稍后再试。", None
    _, tz_label = configured_timezone()
    if action == "wait_custom" or (action == "wait" and not arg):
        return (
            f"请回复本条消息，输入 08:00 设置截止时刻，或 3h、30m 延长排队（{tz_label}）。\n任务 #{task.id[:12]}",
            ForceReply(force_reply=True, input_field_placeholder="08:00 / 3h / 30m"),
        )
    try:
        seconds, end = wait_value({"wait1": "1h", "wait3": "3h"}.get(action, arg), at)
        deadline = end or task.deadline + timedelta(seconds=seconds)
    except (ValueError, OverflowError):
        return wait_hint(), None
    task.deadline = deadline
    task.policy.max_wait_seconds = ceil((deadline - task.created_at).total_seconds())
    store.transition(task, "task.updated", True)
    return WaitUpdated(f"✅ 排队截止时间已改为 {deadline_text(task)}（{tz_label}）")


def format_task_progress(
    task: Task, prefix: str
) -> tuple[str, InlineKeyboardMarkup | None]:
    targets = " → ".join(format_candidate(c) for c in task.policy.priority)
    header_map = {
        "succeeded": "✅ <b>Colab Pilot · 抢卡成功</b>",
        "failed": "❌ <b>Colab Pilot · 抢卡失败</b>",
        "timed_out": "⌛ <b>Colab Pilot · 排队超时</b>",
        "cancelled": "🛑 <b>Colab Pilot · 已取消排队</b>",
    }
    header = header_map.get(task.status, "⚡ <b>Colab Pilot · 自动抢卡中</b>")
    if prefix == "[模拟]":
        header = "[模拟] " + header
    gpu_tag = (
        f" · <code>{html.escape(task.current_gpu.value)}</code>"
        if task.current_gpu
        else ""
    )
    lines = [
        header,
        "",
        f"🎯 <b>目标顺位</b>：<code>{html.escape(targets)}</code>",
        f"🔄 <b>当前状态</b>：{zh_state(task.status)}（第 <code>{task.attempts}</code> 次{gpu_tag}）",
    ]
    if task.error:
        lines.append(f"💬 <b>最近反馈</b>：{html.escape(zh_error(task.error))}")
    tz, tz_label = configured_timezone()
    if (
        task.next_attempt_at
        and task.next_attempt_at < task.deadline
        and task.status in ("waiting", "queued")
    ):
        next_t = task.next_attempt_at.astimezone(tz).strftime("%H:%M:%S")
        lines.append(f"⏱ <b>下次重试</b>：<code>{next_t}</code>")
    lines.append(
        f"🏁 <b>截止时间</b>：<code>{deadline_text(task)}</code>（{tz_label}）"
    )
    rows = []
    if task.status in QUEUE_STATES:
        rows.append(
            [
                InlineKeyboardButton(text=label, callback_data=f"{action}:{task.id}")
                for action, label in (
                    ("wait1", "+1 小时"),
                    ("wait3", "+3 小时"),
                    ("wait_custom", "自定义截止时间"),
                )
            ]
        )
    if task.status in QUEUE_STATES or task.status in ("requesting", "reconciling"):
        rows.append(
            [
                InlineKeyboardButton(
                    text="🛑 取消排队", callback_data=f"cancel_task:{task.id}"
                )
            ]
        )
    kb = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    return "\n".join(lines), kb


def tg_request(path):
    return SimpleNamespace(
        method="POST",
        url=SimpleNamespace(path=path),
        headers={"idempotency-key": uuid4().hex},
        state=SimpleNamespace(request_id=uuid4().hex),
    )


def zh_state(value):
    return STATE_LABELS.get(value, value or "无")


def zh_error(code):
    return ERROR_LABELS.get(code, code)


class Pending(BaseModel):
    id: str


class State(BaseModel):
    events: dict[Notification, bool] = Field(default_factory=notifications)
    enabled: bool = False
    offset: int = 0
    cursor: int = 0
    progress_task_id: str | None = None
    progress_msg_id: int | None = None
    progress_text: str | None = None


def state(store):
    return store.get(State, "settings", False) or State()


def buttons(session, *, allow_deploy=True):
    if not session:
        return None
    actions = (
        ["claim", "stop"]
        if session.status == "unclaimed"
        else (["extend", "deploy", "stop"] if allow_deploy else ["extend", "stop"])
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BUTTON_LABELS[name], callback_data=f"{name}:{session.id}"
                )
                for name in actions
            ]
        ]
    )


QUICK_KEYBOARD_ACTIONS = {
    "📊 状态": ("status", ""),
    "💰 余额": ("balance", ""),
    "🗓 每日开抢": ("daily", ""),
    "⚡ 自动抢卡": ("auto", ""),
    "🎯 抢 G4": ("g4", ""),
    "🔥 抢 H100": ("h100", ""),
    "💎 A100 40G+": ("a100", "40g"),
    "💎 A100 80G": ("a100", "80g"),
    "💎 抢 A100": ("a100", ""),
    "🛑 取消排队": ("cancel", ""),
    "⏹ 释放实例": ("stop", ""),
    "⏱ 延长10分": ("extend", "10"),
    "📖 帮助": ("help", ""),
}

LIVE_KEYBOARD_ROWS = (
    ("📊 状态", "💰 余额", "🗓 每日开抢"),
    ("⚡ 自动抢卡", "🎯 抢 G4", "🔥 抢 H100"),
    ("💎 A100 40G+", "💎 A100 80G", "🛑 取消排队"),
    ("⏱ 延长10分", "⏹ 释放实例", "📖 帮助"),
)

READONLY_KEYBOARD_ROWS = (("📊 状态", "💰 余额", "📖 帮助"),)


def quick_keyboard(*, allow_allocate=True):
    rows = LIVE_KEYBOARD_ROWS if allow_allocate else READONLY_KEYBOARD_ROWS
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="点击快捷按钮或输入指令（如 /auto 23:00）",
    )


def parse(update, user):
    if not user:
        return None
    cb = update.callback_query
    msg = cb.message if cb else update.message
    sender = cb.from_user if cb else getattr(msg, "from_user", None)
    if (
        not msg
        or not sender
        or sender.id != user
        or sender.is_bot
        or msg.chat.type != "private"
        or msg.chat.id != user
    ):
        return None
    # Telegram retains the original date when a long-lived progress card is edited.
    queue_button = cb and (cb.data or "").partition(":")[0] in {
        "wait1",
        "wait3",
        "wait_custom",
        "cancel_task",
    }
    if not queue_button and abs((now() - msg.date).total_seconds()) > (
        900 if cb else 120
    ):
        return None
    if cb:
        action, sep, target = (cb.data or "").partition(":")
        if (
            not sep
            or not target
            or action
            not in (
                "claim",
                "stop",
                "extend",
                "deploy",
                "cancel_task",
                "wait1",
                "wait3",
                "wait_custom",
                "daily_toggle",
            )
        ):
            return None
        if action == "daily_toggle" and target not in ("on", "off"):
            return None
        return action, "", target
    text = (msg.text or "").strip()
    if text in QUICK_KEYBOARD_ACTIONS:
        action, arg = QUICK_KEYBOARD_ACTIONS[text]
        return action, arg, None
    if not text.startswith("/"):
        parent = msg.reply_to_message
        if (
            parent
            and parent.from_user
            and parent.from_user.is_bot
            and abs((now() - parent.date).total_seconds()) <= 300
        ):
            ref = re.search(r"任务 #([0-9a-f]{12})$", parent.text or "")
            if ref:
                return "wait", text, ref[1]
        return None
    action, _, arg = text[1:].partition(" ")
    return action.split("@")[0].lower(), arg.strip(), None


def mock_command(store, action, arg, target):
    if action in ("daily", "daily_toggle"):
        return handle_daily(store, action, arg, target, allow_enable=True)
    task = store.active(Task)
    if action == "cancel_task":
        if not task or task.id != target:
            raise Problem()
        return rt.control(store, task.id, "cancel").status, None
    session = store.active(Session)
    if target and (not session or session.id != target):
        raise Problem()
    if action in ("start", "help"):
        _, tz_label = configured_timezone()
        return COMMANDS.format(tz=tz_label), buttons(session)
    if action == "status":
        daily_view = auto_schedule.view(auto_schedule.load(store), now())
        return (
            f"Task: {task.status if task else '-'} | Session: {session.status if session else '-'} | Daily: {html.escape(format_daily_summary(daily_view))}",
            buttons(session),
        )
    if action == "balance":
        return f"{rt.account(store).balance_cu:.3f} CU", None
    if action in SCHEDULE_COMMANDS:
        policy = store.settings().policy.model_copy(deep=True)
        vram_floor, wait_arg = split_schedule_arg(action, arg)
        if action != "auto":
            select_gpu(policy, action, min_vram_mib=vram_floor)
        end = None
        if wait_arg:
            seconds, end = wait_value(wait_arg, now())
            if seconds:
                policy.max_wait_seconds = seconds
        task = rt.schedule(
            store, Schedule(account_id="mock", policy=policy), deadline=end
        )
        return task.status, None
    if action == "cancel" and task:
        return rt.control(store, task.id, "cancel").status, None
    if action == "logs":
        return "\n".join(
            f"{log.at.isoformat()} {log.message}" for log in store.all(Log)[:8]
        ) or "-", None
    if action == "extend":
        minutes = parse_fixed_extend_minutes(arg)
        if minutes is None:
            return EXTEND_FIXED_HINT, None
        if not session:
            raise Problem("invalid_request", 422)
        result = rt.manage(store, session.id, action, Extend(minutes=minutes))
        return result.status, buttons(result)
    if session and action in ("claim", "stop"):
        result = rt.manage(store, session.id, action, None)
        return result.status, buttons(result) if action != "stop" else None
    if session and action == "deploy":
        item = next((t for t in store.all(Template) if t.is_default), None)
        if not item:
            raise Problem("not_found", 404)
        return deployments.deploy(store, session.id, item.id).status, None
    raise Problem("invalid_request", 422)


class TelegramService:
    def __init__(self, db, access):
        self.db = db
        self.access = access
        token_file = os.getenv("PILOT_BOT_TOKEN_FILE")
        self.token = (
            Path(token_file).read_text(encoding="utf8").strip()
            if token_file
            else os.getenv("PILOT_BOT_TOKEN")
        )
        self.user = int(os.getenv("PILOT_TELEGRAM_USER_ID") or 0)
        self.configured = bool(self.token and self.user > 0)
        if self.configured:
            validate_token(self.token)
        self.connected = False

    def current(self):
        with self.db.transaction() as store:
            return state(store)

    def status(self):
        cfg = self.current()
        enabled = self.configured and cfg.enabled
        return Telegram(
            configured=self.configured,
            enabled=enabled,
            events=cfg.events,
            connected=self.connected and enabled,
        )

    def toggle(self, request, data: Toggle):
        def change(store):
            if data.enabled and not self.configured:
                raise Problem("provider_unavailable", 503)
            cfg = state(store)
            if cfg.enabled != data.enabled:
                cfg.enabled = data.enabled
                cfg.cursor = store.sql("SELECT max(sequence) FROM events").scalar() or 0
            cfg.events.update(data.events)
            store.save(cfg)
            return Telegram(
                events=cfg.events,
                configured=self.configured,
                enabled=cfg.enabled,
                connected=cfg.enabled and self.connected,
            )

        return self.db.mutate(request, data, change)

    async def send_test(self):
        async with Bot(self.token) as bot:
            await bot.send_message(
                self.user,
                "🔔 <b>Colab Pilot · 测试推送成功</b>\n\nTelegram 通知通道连接正常 ✅",
                parse_mode="HTML",
            )

    async def test_push(self, request):
        if not self.configured:
            raise Problem("provider_unavailable", 503)
        delivery_id = uuid4().hex
        key = request.headers["idempotency-key"]

        # Reserve before network I/O. Ambiguous deliveries must never be repeated.
        def reserve(store):
            if not state(store).enabled:
                raise Problem()
            return Pending(id=delivery_id)

        receipt = await asyncio.to_thread(self.db.mutate, request, None, reserve)
        if isinstance(receipt, dict):
            if receipt.get("ok"):
                return Ack.model_validate(receipt)
            raise Problem()
        try:
            await self.send_test()
        except TelegramRetryAfter as exc:
            problem = Problem("rate_limited", 429)
            problem.retry_after = str(exc.retry_after)
            raise problem from None
        except (TelegramAPIError, TimeoutError):
            raise Problem("provider_unavailable", 503) from None
        ack = Ack(id=delivery_id, ok=True)

        def confirm():
            with self.db.transaction(True) as store:
                store.sql(
                    "UPDATE receipts SET response=:result WHERE key=:key",
                    result=ack.model_dump_json(),
                    key=key,
                )

        await asyncio.to_thread(confirm)
        return ack

    def process(self, update):
        parsed = parse(update, self.user)
        with self.db.transaction(True) as store:
            cfg = state(store)
            if not cfg.enabled or update.update_id < cfg.offset:
                return None
            cfg.offset = update.update_id + 1
            store.save(cfg)
            if not parsed:
                return None
            if not self.access or self.access.allow_allocate:
                action, arg, target = parsed
                if action in WAIT_ACTIONS:
                    return adjust_wait(store, action, arg, target)
                if action in SCHEDULE_COMMANDS and arg:
                    _, wait_arg = split_schedule_arg(action, arg)
                    if wait_arg:
                        try:
                            wait_value(wait_arg, now())
                        except ValueError:
                            return wait_hint(), None
            if not self.access:
                try:
                    with store.conn.begin_nested():
                        result, keyboard = mock_command(store, *parsed)
                    return "[MOCK] " + result, keyboard
                except (Problem, ValidationError) as e:
                    return "[MOCK] " + getattr(e, "code", "invalid_request"), None
        if not self.access.allow_allocate:
            action, arg, target = parsed
            if action in ("daily", "daily_toggle"):
                if action == "daily" and not arg:
                    with self.db.transaction() as store:
                        return format_daily_card(
                            auto_schedule.view(auto_schedule.load(store), now()),
                            allow_enable=False,
                        )
                if (action == "daily_toggle" and target == "off") or (
                    action == "daily" and arg.strip().lower() == "off"
                ):
                    with self.db.transaction(True) as store:
                        return handle_daily(
                            store, action, arg, target, allow_enable=False
                        )
                return "[Colab] 当前为只读模式，禁止开启或修改每日自动开抢", None
            if action in ("help", "start"):
                return "[Colab] " + COLAB_READONLY_COMMANDS, None
            if action not in ("balance", "status"):
                return "[Colab] 当前为只读模式，禁止执行申请或释放操作", None
            try:
                account, _ = self.access.read()
                if not account:
                    return "[Colab] 尚未绑定 Google 账号", None
                with self.db.transaction() as store:
                    daily_view = auto_schedule.view(auto_schedule.load(store), now())
                return (
                    f"[Colab] 余额：{account.balance_cu} CU | 消耗速率：{account.rate.cu_per_hour} CU/h | 运行中实例：{account.assignment_count} | 每日开抢：{html.escape(format_daily_summary(daily_view))}",
                    None,
                )
            except Problem as e:
                return "[Colab] " + zh_error(e.code), None
        return self._process_live_colab(*parsed)

    def _process_live_colab(self, action, arg, target):
        if action in ("daily", "daily_toggle"):
            with self.db.transaction(True) as store:
                return handle_daily(store, action, arg, target, allow_enable=True)
        with self.db.transaction() as store:
            task = store.active(Task)
            session = store.active(Session)
            daily_view = auto_schedule.view(auto_schedule.load(store), now())
        if action == "cancel_task":
            if not task or (target and task.id != target):
                return "[Colab] " + zh_error("conflict"), None
            done = self.access.runtime.control(
                tg_request(f"/api/v1/scheduler/tasks/{task.id}/cancel"),
                task.id,
                "cancel",
            )
            return "[Colab] 任务状态：" + zh_state(done.status), None
        if target and (not session or session.id != target):
            return "[Colab] " + zh_error("conflict"), None
        if action in ("help", "start"):
            return (
                COLAB_LIVE_COMMANDS.format(tz=configured_timezone()[1]),
                buttons(session, allow_deploy=False),
            )
        try:
            if action in ("balance", "status"):
                account, _ = self.access.read()
                if not account:
                    return (
                        "🔑 <b>尚未绑定 Google 账号</b>\n请先在 Web 后台完成 OAuth 登录。",
                        None,
                    )
                rate_val = (
                    f"{account.rate.cu_per_hour:.2f} CU/h"
                    if account.rate.cu_per_hour is not None
                    else "未知"
                )
                task_line = (
                    f"{zh_state(task.status)}（<code>{task.current_gpu.value}</code> · 第 {task.attempts} 次）"
                    if task and task.current_gpu
                    else (zh_state(task.status) if task else "无")
                )
                if session:
                    reg = f" · {html.escape(session.region)}" if session.region else ""
                    gpu_s = session.gpu.value if session.gpu else "GPU"
                    sess_line = (
                        f"{zh_state(session.status)}（<code>{gpu_s}</code>{reg}）"
                    )
                else:
                    sess_line = "无"
                if task:
                    task_line += (
                        f" · 截止 {deadline_text(task)}（{configured_timezone()[1]}）"
                    )
                lines = [
                    "📊 <b>Colab Pilot · 实时概览</b>",
                    "",
                    f"💰 <b>剩余额度</b>：<code>{account.balance_cu:.2f} CU</code>",
                    f"🔥 <b>消耗速率</b>：<code>{rate_val}</code>",
                    f"📋 <b>调度任务</b>：{task_line}",
                    f"🖥 <b>运行实例</b>：{sess_line}",
                ]
                if session:
                    lines.extend(format_session_expiry_lines(session))
                lines.append(
                    f"🗓 <b>每日开抢</b>：{html.escape(format_daily_summary(daily_view))}"
                )
                card = "\n".join(lines)
                return card, buttons(session, allow_deploy=False)
            if action in SCHEDULE_COMMANDS:
                vram_floor, wait_arg = split_schedule_arg(action, arg)
                seconds, end = wait_value(wait_arg, now()) if wait_arg else (None, None)
                account, _ = self.access.read()
                if not account:
                    return "🔑 <b>尚未绑定 Google 账号</b>", None
                with self.db.transaction() as store:
                    policy = store.settings().policy.model_copy(deep=True)
                if action != "auto":
                    select_gpu(policy, action, min_vram_mib=vram_floor)

                if seconds:
                    policy.max_wait_seconds = seconds
                created = self.access.runtime.schedule(
                    tg_request("/api/v1/scheduler/tasks"),
                    Schedule(account_id=account.id, policy=policy),
                    deadline=end,
                )
                targets = " → ".join(
                    format_candidate(c) for c in created.policy.priority
                )
                return (
                    f"🚀 <b>已提交抢卡任务</b>\n"
                    f"🎯 目标：<code>{html.escape(targets)}</code> · 状态：{zh_state(created.status)}\n🏁 截止：{deadline_text(created)}（{configured_timezone()[1]}）",
                    None,
                )
            if action == "cancel" and task:
                done = self.access.runtime.control(
                    tg_request(f"/api/v1/scheduler/tasks/{task.id}/cancel"),
                    task.id,
                    "cancel",
                )
                return f"🛑 <b>任务状态</b>：{zh_state(done.status)}", None
            if action == "extend":
                minutes = parse_fixed_extend_minutes(arg)
                if minutes is None:
                    return EXTEND_FIXED_HINT, None
            if session and action in ("claim", "extend", "stop"):
                body = (
                    Extend(minutes=FIXED_EXTEND_MINUTES) if action == "extend" else None
                )
                res = self.access.runtime.manage(
                    tg_request(f"/api/v1/sessions/{session.id}/{action}"),
                    session.id,
                    action,
                    body,
                )
                extra = ""
                if action != "stop":
                    expiry_lines = format_session_expiry_lines(res)
                    if expiry_lines:
                        extra = "\n" + "\n".join(expiry_lines)
                icon = "🛑" if action == "stop" else "✅"
                return (
                    f"{icon} <b>实例状态</b>：{zh_state(res.status)}{extra}",
                    buttons(res, allow_deploy=False) if action != "stop" else None,
                )
            return f"⚠️ {html.escape(zh_error('invalid_request'))}", None
        except (Problem, ValidationError) as e:
            return (
                f"⚠️ {html.escape(zh_error(getattr(e, 'code', 'invalid_request')))}",
                None,
            )

    async def notify(self, bot):
        cfg = await asyncio.to_thread(self.current)
        if not cfg.enabled:
            return
        latest, events = await asyncio.to_thread(batch, self.db, cfg.cursor)
        if events == []:
            return
        cursor = latest
        prefix = "[Colab]" if self.access else "[模拟]"
        prog_tid = cfg.progress_task_id
        prog_mid = cfg.progress_msg_id
        prog_text = cfg.progress_text
        for event in events or []:
            if event.type == "task.started" and cfg.events.get("task.started", False):
                with self.db.transaction() as store:
                    task = store.get(Task, event.resource_id, False)
                if task:
                    text, kb = format_task_progress(task, prefix)
                    sent = await bot.send_message(
                        self.user, text, reply_markup=kb, parse_mode="HTML"
                    )
                    prog_tid = task.id
                    prog_mid = getattr(sent, "message_id", None)
                    prog_text = text
                else:
                    await bot.send_message(
                        self.user, EVENT_LABELS["task.started"], parse_mode="HTML"
                    )
            elif (
                event.type
                in ("task.updated", "task.succeeded", "task.failed", "task.timed_out")
                and prog_tid
                and prog_mid
                and event.resource_id == prog_tid
            ):
                with self.db.transaction() as store:
                    task = store.get(Task, prog_tid, False)
                if task:
                    text, kb = format_task_progress(task, prefix)
                    if text != prog_text:
                        try:
                            await bot.edit_message_text(
                                text,
                                chat_id=self.user,
                                message_id=prog_mid,
                                reply_markup=kb,
                                parse_mode="HTML",
                            )
                            prog_text = text
                        except TelegramAPIError:
                            pass
                    if task.status in ("succeeded", "failed", "timed_out", "cancelled"):
                        prog_tid = prog_mid = prog_text = None
                if event.type != "task.updated" and cfg.events.get(event.type, False):
                    keyboard = None
                    if event.type == "task.succeeded":
                        with self.db.transaction() as store:
                            session = store.active(Session)
                            if session and session.task_id == event.resource_id:
                                keyboard = buttons(
                                    session, allow_deploy=not self.access
                                )
                    label = EVENT_LABELS.get(event.type, event.type)
                    await bot.send_message(
                        self.user, label, reply_markup=keyboard, parse_mode="HTML"
                    )
            elif cfg.events.get(event.type, False):
                keyboard = None
                if event.type == "task.succeeded":
                    with self.db.transaction() as store:
                        session = store.active(Session)
                        if session and session.task_id == event.resource_id:
                            keyboard = buttons(session, allow_deploy=not self.access)
                label = EVENT_LABELS.get(event.type, event.type)
                await bot.send_message(
                    self.user, label, reply_markup=keyboard, parse_mode="HTML"
                )
            cursor = event.sequence
        with self.db.transaction(True) as store:
            fresh = state(store)
            if fresh.enabled and fresh.cursor == cfg.cursor:
                fresh.cursor = cursor
                fresh.progress_task_id = prog_tid
                fresh.progress_msg_id = prog_mid
                fresh.progress_text = prog_text
                store.save(fresh)

    async def clear_wait(self, bot, ids):
        await asyncio.sleep(5)
        try:
            await bot.delete_messages(chat_id=self.user, message_ids=ids)
        except (TelegramAPIError, TimeoutError):
            pass

    def reply_keyboard(self):
        return quick_keyboard(
            allow_allocate=not self.access or bool(self.access.allow_allocate)
        )

    async def respond(self, bot, update, result, pending):
        temporary = isinstance(result, WaitUpdated)
        if update.callback_query:
            if temporary:
                await bot.answer_callback_query(
                    update.callback_query.id, text=result.text
                )
                return
            await bot.answer_callback_query(update.callback_query.id)
        markup = (
            result[1] if result[1] is not None or temporary else self.reply_keyboard()
        )
        sent = await bot.send_message(
            self.user, result[0], reply_markup=markup, parse_mode="HTML"
        )
        if (
            not temporary
            and not update.callback_query
            and update.message
            and isinstance(result[1], InlineKeyboardMarkup)
        ):
            text = (update.message.text or "").strip()
            action = (
                QUICK_KEYBOARD_ACTIONS[text][0]
                if text in QUICK_KEYBOARD_ACTIONS
                else (
                    text[1:].partition(" ")[0].split("@")[0].lower()
                    if text.startswith("/")
                    else None
                )
            )
            if action in ("start", "help"):
                await bot.send_message(
                    self.user,
                    "⌨️ 底部快捷键盘已就绪",
                    reply_markup=self.reply_keyboard(),
                    parse_mode="HTML",
                )
        if temporary:
            msg = update.message
            ids = [msg.message_id, sent.message_id]
            parent = msg.reply_to_message
            if (
                not msg.text.strip().startswith("/")
                and parent
                and parent.from_user
                and parent.from_user.id == bot.id
            ):
                ids.append(parent.message_id)
            job = asyncio.create_task(self.clear_wait(bot, ids))
            pending.add(job)
            job.add_done_callback(pending.discard)

    async def run(self):
        if not self.configured:
            return
        async with Bot(self.token) as bot:
            pending = set()
            try:
                await bot.set_my_commands(BOT_MENU)
            except TelegramAPIError:
                pass
            while True:
                cfg = await asyncio.to_thread(self.current)
                if not cfg.enabled:
                    self.connected = False
                    await asyncio.sleep(1)
                    continue
                try:
                    updates = await bot.get_updates(
                        offset=cfg.offset,
                        timeout=3,
                        allowed_updates=["message", "callback_query"],
                    )
                    self.connected = True
                    for update in updates:
                        try:
                            result = await asyncio.to_thread(self.process, update)
                        except Exception:  # noqa: BLE001 - keep polling alive
                            result = ("[Colab] 操作失败，请稍后重试", None)
                        if result:
                            await self.respond(bot, update, result, pending)
                    await self.notify(bot)
                except (TelegramAPIError, TimeoutError) as exc:
                    self.connected = False
                    await asyncio.sleep(
                        exc.retry_after if isinstance(exc, TelegramRetryAfter) else 10
                    )
