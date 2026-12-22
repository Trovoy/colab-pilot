"""Local simulation only. No credentials, subprocesses or remote connections."""

import asyncio
from datetime import timedelta
from math import ceil
from uuid import UUID, uuid4, uuid5

import auto_schedule
import billing
import deployments
from models import (
    Account,
    AttemptRecord,
    Gpu,
    Hardware,
    Metrics,
    Rate,
    Schedule,
    Session,
    Task,
    Template,
)
from scheduler import Allocation, attempt
from storage import Problem, now

VRAM = {"T4": 15000, "L4": 23000, "G4": 95000, "H100": 81000, "A100": 81000}
HOURLY = 10


class MockProvider:
    async def allocate(self, gpu):
        return Allocation(uuid4().hex, gpu, VRAM[gpu])

    async def inventory(self):
        return []


def rate(value):
    return Rate(source="estimated", cu_per_hour=value, observed_at=now())


def hardware():
    return [
        Hardware(gpu=gpu, selectable=True, vram_options_mib=[], rate=rate(HOURLY))
        for gpu in Gpu
    ]


def snapshot(session, at):
    if session and session.started_at and not session.ended_at:
        seconds = max(0, (at - session.started_at).total_seconds())
        session.uptime_seconds = int(seconds)
        if session.account_id == "mock":
            session.estimated_cu = seconds * HOURLY / 3600
    return session


def account(store):
    sessions = store.all(Session)
    at = now()
    spent = sum(snapshot(s, at).estimated_cu for s in sessions)
    count = sum(s.status != "released" for s in sessions)
    return Account(
        id="mock",
        email=None,
        status="connected",
        balance_cu=max(0, 1000 - spent),
        rate=rate(count * HOURLY),
        assignment_count=count,
        sampled_at=at,
    )


def add(at, seconds):
    try:
        return at + timedelta(seconds=seconds)
    except OverflowError:
        raise Problem("invalid_request", 422) from None


def validate(policy):
    if policy.retry.cap_seconds < policy.retry.initial_seconds or len(
        {item.gpu for item in policy.priority}
    ) != len(policy.priority):
        raise Problem("invalid_request", 422)
    add(now(), policy.max_wait_seconds)
    add(now(), policy.retry.cap_seconds)


def preflight(store, data):
    if data.account_id != "mock":
        raise Problem("not_found", 404)
    if data.template_id:
        deployments.validate(store.get(Template, data.template_id))
    config = store.settings()
    policy = data.policy or config.policy
    validate(policy)
    report = billing.evaluate(
        "mock",
        account(store),
        int(store.active(Session) is not None),
        config,
        policy,
        {g: rate(HOURLY) for g in Gpu},
        busy=bool(store.active(Task)),
    )
    report.retry_at = store.retry_at("mock")
    if report.retry_at:
        report.allowed = False
        report.blockers = [*report.blockers, "rate_limited"]
    return report


def schedule(store, data, *, deadline=None):
    store.check_throttle("mock")
    report = preflight(store, data)
    if not report.allowed:
        raise Problem(report.blockers[0])
    policy = (data.policy or store.settings().policy).model_copy(deep=True)
    at = now()
    if deadline is not None:
        if deadline <= at:
            raise Problem("timeout")
        policy.max_wait_seconds = ceil((deadline - at).total_seconds())
    task = Task(
        id=uuid4().hex,
        account_id="mock",
        policy=policy,
        template_id=data.template_id,
        status="queued",
        created_at=at,
        deadline=deadline or add(at, policy.max_wait_seconds),
        next_attempt_at=at,
        attempts=0,
        current_gpu=None,
        session_id=None,
        error=None,
        finished_at=None,
    )
    return store.transition(task, "task.started", True)


def finish(store, task, status, error=None):
    task.status = status
    task.error = error
    task.finished_at = now()
    task.next_attempt_at = None
    return store.transition(
        task, "task.updated" if status == "cancelled" else "task." + status, False
    )


def control(store, id, action):
    task = store.get(Task, id)
    if task.status == "reconciling" and action == "cancel":
        # The local simulator has no external resources to orphan.
        return finish(store, task, "cancelled")
    if task.status not in ("queued", "waiting", "paused"):
        raise Problem()
    if now() >= task.deadline:
        return finish(store, task, "timed_out", "timeout")
    if action == "cancel":
        return finish(store, task, "cancelled")
    if action == "pause" and task.status != "paused":
        task.status = "paused"
    elif action == "resume" and task.status == "paused":
        task.status = (
            "queued"
            if not task.next_attempt_at or task.next_attempt_at <= now()
            else "waiting"
        )
    else:
        raise Problem()
    return store.transition(task, "task.updated", True)


def budget_stop(store, session):
    config = store.settings()
    prior = sum(s.estimated_cu for s in store.all(Session) if s.id != session.id)
    budget = billing.available_budget(1000 - prior, config)
    seconds = billing.affordable_seconds(budget, session.rate.cu_per_hour)
    return add(session.started_at, seconds or 0)


def release(store, session):
    at = now()
    current = deployments.running(store, session.id)
    if current:
        deployments.cancel(store, current)
    snapshot(session, at)
    session.status = "released"
    session.ended_at = at
    session.claim_by = None
    session.stop_at = None
    return store.transition(session, "session.released", False)


def manage(store, id, action, body=None):
    session = snapshot(store.get(Session, id), now())
    if session.ownership != "pilot" or session.account_id != "mock":
        raise Problem("ownership_unknown", 403)
    if session.status not in ("unclaimed", "active"):
        raise Problem()
    if action == "stop":
        return release(store, session)
    if session.stop_at <= now() or (session.claim_by and session.claim_by <= now()):
        raise Problem()
    if action == "claim" and session.status == "unclaimed":
        session.status = "active"
        session.claim_by = None
    elif action == "extend" and session.status == "active":
        proposed = add(session.stop_at, body.minutes * 60)
        if proposed > budget_stop(store, session):
            raise Problem("rate_exceeded")
        session.stop_at = proposed
    else:
        raise Problem()
    return store.transition(session, "session.updated", True)


def attempt_id(task):
    return uuid5(UUID(task.id), str(task.attempts)).hex


def record_result(store, task, result=None):
    record = store.get(AttemptRecord, attempt_id(task), False)
    if not record:
        return
    record.status = task.status
    record.finished_at = now()
    record.error = task.error
    record.next_attempt_at = task.next_attempt_at
    if result and result.observed is not None:
        record.observed_count = len(result.observed)
    if result and result.allocation:
        record.allocated_gpu = result.allocation.gpu
        record.vram_mib = result.allocation.vram_mib
    store.save(record)


def reserve(db):
    with db.transaction(True) as store:
        at = now()
        session = snapshot(store.active(Session), at)
        if session:
            if session.ownership != "pilot" or session.account_id != "mock":
                auto_schedule.mark_busy_if_pending(store, at)
                return
            if session.stop_at <= at or (session.claim_by and session.claim_by <= at):
                release(store, session)
                return
            auto_schedule.mark_busy_if_pending(store, at)
            current = deployments.running(store, session.id)
            if current:
                result = deployments.advance(store, session, current)
                if (
                    result.status == "failed"
                    and store.settings().release_on_deploy_failure
                ):
                    release(store, session)
                    return
            if min(
                session.stop_at, session.claim_by or session.stop_at
            ) <= at + timedelta(minutes=5):
                limit = min(
                    session.stop_at, session.claim_by or session.stop_at
                ).isoformat()
                row = store.sql(
                    "SELECT payload FROM records WHERE kind='Warning' AND id=:id",
                    id=session.id,
                ).scalar()
                if row != limit:
                    store.sql(
                        "INSERT OR REPLACE INTO records(kind,id,payload) VALUES('Warning',:id,:deadline)",
                        id=session.id,
                        deadline=limit,
                    )
                    store.emit("session.stopping", session.id)
            return
        task = store.active(Task)
        if not task:
            sched = auto_schedule.load(store)
            window = auto_schedule.pending_window(sched, at)
            if not window:
                return
            try:
                with store.conn.begin_nested():
                    created = schedule(
                        store,
                        Schedule(
                            account_id="mock",
                            policy=sched.policy.model_copy(deep=True)
                            if sched.policy
                            else None,
                            template_id=sched.template_id,
                        ),
                        deadline=window.end,
                    )
            except Problem as exc:
                transient = exc.code in auto_schedule.TRANSIENT_ERRORS
                retry_until = (
                    store.retry_at("mock") if exc.code == "rate_limited" else None
                )
                if retry_until:
                    retry_until = max(
                        retry_until, add(at, auto_schedule.TRANSIENT_BACKOFF_SECONDS)
                    )
                outcome = (
                    "skipped_busy"
                    if exc.code == "conflict"
                    else "skipped_error"
                    if transient
                    else "skipped_blocked"
                )
                if exc.code == "low_balance":
                    store.emit("account.low_balance", "mock")
                auto_schedule.record_outcome(
                    store,
                    window,
                    outcome,
                    at=at,
                    error=exc.code,
                    retry_at=retry_until,
                    consume_window=not transient,
                )
                return
            auto_schedule.record_outcome(
                store,
                window,
                "triggered",
                at=at,
                task_id=created.id,
                consume_window=True,
            )
            return
        if task.status == "reconciling":
            auto_schedule.mark_busy_if_pending(store, at)
            return
        if task.status == "requesting":
            auto_schedule.mark_busy_if_pending(store, at)
            task.status = "reconciling"
            task.error = "allocation_uncertain"
            record_result(store, task)
            store.transition(task, "task.updated", True)
            return
        if task.deadline <= at:
            finish(store, task, "timed_out", "timeout")
            return
        auto_schedule.mark_busy_if_pending(store, at)
        if task.status == "paused" or (
            task.next_attempt_at and task.next_attempt_at > at
        ):
            return
        until = store.retry_at("mock")
        if until:
            task.next_attempt_at = min(task.deadline, until)
            store.save(task, True)
            return
        report = billing.evaluate(
            "mock",
            account(store),
            0,
            store.settings(),
            task.policy,
            {g: rate(HOURLY) for g in Gpu},
        )
        if not report.allowed:
            if "low_balance" in report.blockers:
                store.emit("account.low_balance", "mock")
            finish(store, task, "failed", report.blockers[0])
            return
        choices = task.policy.priority
        task.current_gpu = choices[task.attempts % len(choices)].gpu
        task.attempts += 1
        task.next_attempt_at = None
        task.error = None
        task.status = "requesting"
        store.save(
            AttemptRecord(
                id=attempt_id(task),
                task_id=task.id,
                number=task.attempts,
                gpu=task.current_gpu,
                status=task.status,
                started_at=at,
            )
        )
        return store.transition(task, "task.updated", True)


def complete(db, task, result):
    with db.transaction(True) as store:
        current = store.active(Task)
        if not current or current.id != task.id or current.status != "requesting":
            return
        if current.attempts != task.attempts:
            return
        apply_result(store, task, result)
        record_result(store, task, result)


def apply_result(store, task, result):
    at = now()
    if result.retry_after is not None:
        store.defer("mock", result.retry_after)
    if result.error == "hardware_mismatch":
        return finish(store, task, "failed", result.error)
    if result.state == "reconciling":
        task.status = result.state
        task.error = result.error
        return store.transition(task, "task.updated", True)
    if at >= task.deadline and result.allocation:
        task.status = "reconciling"
        task.error = "allocation_uncertain"
        return store.transition(task, "task.updated", True)
    if at >= task.deadline or result.state == "timed_out":
        return finish(store, task, "timed_out", "timeout")
    if result.state == "failed":
        return finish(store, task, "failed", result.error)
    if result.state != "succeeded":
        task.status = result.state
        task.error = result.error
        task.next_attempt_at = (
            min(task.deadline, add(at, result.delay)) if result.delay else None
        )
        return store.transition(task, "task.updated", True)
    config = store.settings()
    task.session_id = result.allocation.endpoint
    finish(store, task, "succeeded")
    metrics = Metrics(
        source="mock",
        sampled_at=at,
        gpu_name="Mock " + task.current_gpu,
        vram_total_mib=result.allocation.vram_mib,
        vram_used_mib=None,
        gpu_percent=None,
        cpu_percent=None,
        memory_percent=None,
        disk_percent=None,
    )
    session = Session(
        id=task.session_id,
        task_id=task.id,
        account_id="mock",
        ownership="pilot",
        status="unclaimed",
        gpu=task.current_gpu,
        region=None,
        metrics=metrics,
        rate=rate(HOURLY),
        estimated_cu=0,
        started_at=at,
        uptime_seconds=0,
        claim_by=add(at, config.claim_minutes * 60),
        stop_at=add(at, config.run_minutes * 60),
        ended_at=None,
        watchdog="unavailable",
        access="unavailable",
    )
    session.stop_at = min(session.stop_at, budget_stop(store, session))
    store.transition(session, "session.updated", True)
    if task.template_id:
        item = deployments.deploy(store, session.id, task.template_id, automatic=True)
        if item.status == "failed" and config.release_on_deploy_failure:
            release(store, session)


async def tick(db, provider):
    task = await asyncio.to_thread(reserve, db)
    if task:
        if provider is None:
            from colab_attempt import simulation

            provider = simulation(attempt_id(task), VRAM)
        result = await attempt(
            provider,
            task.policy,
            task.attempts - 1,
            (task.deadline - now()).total_seconds(),
        )
        await asyncio.to_thread(complete, db, task, result)


async def worker(db, provider):
    while True:
        await tick(db, provider)
        await asyncio.sleep(1)
