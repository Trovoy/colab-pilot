"""Opt-in live Colab GPU scheduling and Pilot-owned runtime lifecycle."""

import asyncio
import hashlib
import json
import logging
import threading
from datetime import datetime, timedelta
from math import ceil
from random import random
from urllib.parse import urlsplit
from uuid import UUID, uuid4, uuid5

from colab_cli import client
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials
from pydantic import BaseModel

import auto_schedule
import billing
import colab_exec
import deployments
from colab_attempt import SingleAttempt, retry_seconds
from models import (
    AttemptRecord,
    Deployment,
    ErrorCode,
    Gpu,
    Metrics,
    Rate,
    Session,
    Stage,
    StageName,
    Task,
    Template,
)
from runtime import add, validate
from scheduler import Allocation, Result, attempt, retry_delay
from storage import Problem, now


class OwnedEndpoint(BaseModel):
    id: str
    account_id: str
    endpoint: str
    task_id: str
    start_balance_cu: float | None = None
    last_balance_cu: float | None = None
    balance_spent_cu: float | None = None
    rate_spent_cu: float = 0
    sampled_at: datetime | None = None
    watchdog_started: bool = False
    watchdog_extend: bool = False
    watchdog_retry_at: datetime | None = None
    proxy_url: str | None = None
    release_retry_at: datetime | None = None
    missing_since: datetime | None = None
    next_probe_at: datetime | None = None


KEEPALIVE_INTERVAL_SECONDS = 240
KEEPALIVE_RETRY_SECONDS = 60


class CancelIntent(BaseModel):
    id: str


class ReconcileHint(BaseModel):
    id: str
    error: ErrorCode


class PendingHardware(BaseModel):
    id: str
    endpoint: str
    gpu: Gpu
    allocated_at: datetime
    balance: float | None
    retry_at: datetime | None = None
    release_reason: str | None = None
    vram_mib: int | None = None
    release_acknowledged: bool = False
    protected: bool = False


class LiveSession(AuthorizedSession):
    def request(self, method, url, **kwargs):
        parsed = urlsplit(url)
        allowed = (
            method == "GET"
            and url
            in {
                "https://openidconnect.googleapis.com/v1/userinfo",
                "https://colab.research.google.com/tun/m/ccu-info",
                "https://colab.research.google.com/tun/m/assignments",
            }
        ) or (
            method in {"GET", "POST"}
            and parsed.scheme == "https"
            and parsed.netloc == "colab.research.google.com"
            and (
                parsed.path == "/tun/m/assign"
                or parsed.path.startswith("/tun/m/unassign/")
            )
        )
        if not allowed:
            raise Problem("forbidden", 403)
        timeout = 90 if method == "POST" and parsed.path == "/tun/m/assign" else 30
        kwargs.update(timeout=timeout, allow_redirects=False)
        return super().request(method, url, **kwargs)


def session_id_for(account_id, endpoint):
    return hashlib.sha256(f"{account_id}/{endpoint}".encode()).hexdigest()[:32]


def attempt_id(task):
    return uuid5(UUID(task.id), str(task.attempts)).hex


def unavailable_rate():
    return Rate(source="unavailable", cu_per_hour=None, observed_at=None)


def empty_metrics():
    return Metrics(**dict.fromkeys(Metrics.model_fields.keys() - {"source"}))


def finish(store, task, status, error=None):
    store.sql("DELETE FROM records WHERE kind='CancelIntent' AND id=:id", id=task.id)
    task.status = status
    task.error = error
    task.finished_at = now()
    task.next_attempt_at = None
    return store.transition(
        task, "task.updated" if status == "cancelled" else "task." + status, False
    )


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


def mark_sync_needed(session, owned):
    owned.watchdog_started |= session.watchdog == "armed"
    owned.watchdog_retry_at = None
    session.watchdog = "failed"


def remaining_seconds(session, owned, account, config):
    if (
        owned.sampled_at
        and account.sampled_at
        and account.sampled_at < owned.sampled_at
    ):
        return None
    balance = account.balance_cu
    previous = (
        owned.last_balance_cu
        if owned.last_balance_cu is not None
        else owned.start_balance_cu
    )
    if owned.balance_spent_cu is None:
        owned.balance_spent_cu = session.estimated_cu or 0.0
    if balance is not None:
        if previous is not None:
            owned.balance_spent_cu = round(
                owned.balance_spent_cu + max(0, previous - balance), 6
            )
        owned.last_balance_cu = balance
    sampled = account.sampled_at
    since = owned.sampled_at or session.started_at
    if sampled and since and sampled > since:
        if account.assignment_count == 1 and account.rate.cu_per_hour:
            owned.rate_spent_cu += (
                (sampled - since).total_seconds() * account.rate.cu_per_hour / 3600
            )
        owned.sampled_at = sampled
    spent = max(owned.balance_spent_cu, owned.rate_spent_cu)
    session.estimated_cu = spent
    budget = billing.available_budget(balance, config)
    if spent >= config.max_session_cu or budget == 0:
        return 0
    if budget is None or account.assignment_count != 1:
        return None
    return billing.affordable_seconds(
        min(config.max_session_cu - spent, budget), account.rate.cu_per_hour
    )


class ColabRuntime:
    def __init__(self, access):
        self.access = access
        self.db = access.db
        self._lease_lock = threading.Lock()
        self._release_lock = threading.Lock()
        self._probe_lock = threading.Lock()
        self._deploy_tasks: set[str] = set()
        self._probe_tasks: set[str] = set()

    def _executor(self, session_id):
        info = self.access.proxy_for(session_id)
        if not info:
            self.access.cache = None
            self.access.read()
            info = self.access.proxy_for(session_id)
        if not info:
            raise Problem("provider_unavailable", 503)
        return colab_exec.RuntimeExecutor(info[0], info[1])

    def _sync_watchdog(self, session_id):
        with self._lease_lock:
            with self.db.transaction() as store:
                session = store.get(Session, session_id, False)
                if not session or session.status not in ("unclaimed", "active"):
                    return
                owned = store.get(OwnedEndpoint, session_id)
                expires = min(session.stop_at, session.claim_by or session.stop_at)
            try:
                executor = self._executor(session_id)
                if owned.watchdog_started or session.watchdog == "armed":
                    ok, _ = colab_exec.renew_watchdog(
                        executor,
                        session_id,
                        expires.timestamp(),
                        extend=owned.watchdog_extend,
                    )
                else:
                    ok, _ = colab_exec.arm_watchdog(
                        executor,
                        session_id,
                        expires.timestamp(),
                        session.stop_at.timestamp(),
                    )
            except Exception:  # noqa: BLE001 - never log proxy credentials
                ok = False
            with self.db.transaction(True) as store:
                current = store.get(Session, session_id, False)
                if current and current.status in ("unclaimed", "active"):
                    fresh = store.get(OwnedEndpoint, session_id)
                    if fresh.task_id != owned.task_id:
                        return current
                    fresh.watchdog_started |= ok or session.watchdog == "armed"
                    if (current.stop_at, current.claim_by) != (
                        session.stop_at,
                        session.claim_by,
                    ):
                        store.save(fresh)
                        return current
                    if ok:
                        fresh.watchdog_extend = False
                        fresh.next_probe_at = add(now(), KEEPALIVE_INTERVAL_SECONDS)
                    fresh.watchdog_retry_at = None if ok else add(now(), 15)
                    store.save(fresh)
                    current.watchdog = "armed" if ok else "failed"
                    store.transition(current, "session.updated", True)
                    return current

    def _can_probe(self, store, session_id, expected_task_id, at):
        session = store.get(Session, session_id, False)
        owned = store.get(OwnedEndpoint, session_id, False)
        return (
            session is not None
            and owned is not None
            and owned.task_id == expected_task_id
            and session.status == "active"
            and session.watchdog == "armed"
            and session.stop_at is not None
            and session.stop_at > at
            and (session.claim_by is None or session.claim_by > at)
            and not deployments.running(store, session_id)
            and not self._release_lock.locked()
        )

    def _keepalive_probe_sync(self, session_id, expected_task_id):
        if not self._probe_lock.acquire(blocking=False):
            return
        try:
            if not self._lease_lock.acquire(blocking=False):
                return
            try:
                with self.db.transaction() as store:
                    if not self._can_probe(store, session_id, expected_task_id, now()):
                        return
                try:
                    executor = self._executor(session_id)
                except Exception:  # noqa: BLE001 - transient proxy failure must never release session
                    ok, metrics = False, None
                else:
                    with self.db.transaction() as store:
                        if not self._can_probe(
                            store, session_id, expected_task_id, now()
                        ):
                            return
                    try:
                        ok, metrics = colab_exec.probe_metrics(executor)
                    except Exception:  # noqa: BLE001 - transient probe failure must never release session
                        ok, metrics = False, None
                with self.db.transaction(True) as store:
                    current = store.get(Session, session_id, False)
                    fresh = store.get(OwnedEndpoint, session_id, False)
                    at = now()
                    if (
                        not current
                        or not fresh
                        or fresh.task_id != expected_task_id
                        or current.status != "active"
                    ):
                        return
                    fresh.next_probe_at = add(
                        at,
                        KEEPALIVE_INTERVAL_SECONDS if ok else KEEPALIVE_RETRY_SECONDS,
                    )
                    store.save(fresh)
                    if metrics is not None and current.stop_at and current.stop_at > at:
                        current.metrics = metrics
                        store.transition(current, "session.updated", True)
            finally:
                self._lease_lock.release()
        finally:
            self._probe_lock.release()

    def _create_deployment(
        self, store, session_id, template_id, config=None, automatic=False
    ):
        session = store.get(Session, session_id, False)
        owned = store.get(OwnedEndpoint, session_id, False)
        if not session or not owned or session.ownership != "pilot":
            raise Problem("ownership_unknown", 403)
        if session.status != ("unclaimed" if automatic else "active"):
            raise Problem()
        if deployments.running(store, session_id):
            raise Problem()
        if config is None:
            if not template_id:
                raise Problem("invalid_request", 422)
            config = deployments.configuration(store.get(Template, template_id))
        deployments.validate(config)
        at = now()
        stages = [Stage(name=name, status="pending") for name in StageName]
        item = Deployment(
            id=uuid4().hex,
            session_id=session_id,
            template_id=template_id,
            status="running",
            configuration=config,
            stages=stages,
            created_at=at,
            finished_at=None,
            error=None,
        )
        return store.transition(item, "deployment.started", False, "running")

    def start_deployment(self, request, data):
        if not self.access.allow_allocate:
            raise Problem("unsupported", 501)
        return self.db.mutate(
            request,
            data,
            lambda s: self._create_deployment(s, data.session_id, data.template_id),
        )

    def cancel_deployment(self, request, id):
        if not self.access.allow_allocate:
            raise Problem("unsupported", 501)
        return self.db.mutate(
            request,
            None,
            lambda store: deployments.cancel(store, store.get(Deployment, id)),
        )

    def redeploy(self, request, id):
        if not self.access.allow_allocate:
            raise Problem("unsupported", 501)

        def repeat(store):
            item = store.get(Deployment, id)
            return self._create_deployment(
                store, item.session_id, item.template_id, item.configuration
            )

        return self.db.mutate(request, None, repeat)

    def _execute_deployment_sync(self, dep_id):
        with self.db.transaction() as store:
            dep = store.get(Deployment, dep_id, False)
            if not dep or dep.status != "running":
                return
            session_id = dep.session_id
            config = dep.configuration

        def on_stage(stage_name, status, detail):
            with self.db.transaction(True) as store:
                current = store.get(Deployment, dep_id, False)
                if not current or current.status != "running":
                    return False
                at = now()
                for stage in current.stages:
                    if stage.name == stage_name:
                        stage.status = status
                        if status == "running" and not stage.started_at:
                            stage.started_at = at
                        if status in ("succeeded", "failed", "cancelled"):
                            stage.finished_at = at
                        if status == "failed":
                            stage.error = "deployment_failed"
                        break
                store.transition(
                    current,
                    "deployment.updated",
                    False,
                    f"{stage_name.value}: {status}",
                )
            return True

        failed_reason = None
        try:
            with self._probe_lock:
                executor = self._executor(session_id)
                ok = colab_exec.run_deployment_stages(executor, config, on_stage)
            if not ok:
                failed_reason = "deployment_failed"
        except Exception:  # noqa: BLE001
            failed_reason = "deployment_failed"

        should_release = False
        with self.db.transaction(True) as store:
            current = store.get(Deployment, dep_id, False)
            if not current or current.status != "running":
                return
            current.finished_at = now()
            if failed_reason:
                current.status = "failed"
                current.error = "deployment_failed"
                store.transition(current, "deployment.failed", False, failed_reason)
                should_release = store.settings().release_on_deploy_failure
                if should_release:
                    session = store.get(Session, session_id)
                    session.status = "releasing"
                    store.transition(session, "session.stopping", True)
            else:
                current.status = "succeeded"
                store.transition(current, "deployment.succeeded", False, "succeeded")
        if should_release:
            try:
                self.release_owned(session_id)
            except Problem:
                pass

    def _credentials(self):
        vault = self.access.vault()
        if not vault:
            raise Problem("auth_expired", 403)
        raw, email = json.loads(self.access.cipher.decrypt(vault.ciphertext.encode()))
        creds = Credentials.from_authorized_user_info(json.loads(raw))
        return vault.id, email, raw, creds

    def _save_if_refreshed(self, vault_id, email, raw, creds):
        if creds.to_json() != raw:
            with self.db.transaction(True) as store:
                store.save(self.access.seal(vault_id, creds, email))

    def _unassign_remote(self, endpoint, account_id):
        vault_id, email, raw, creds = self._credentials()
        if vault_id != account_id:
            raise Problem("ownership_unknown", 403)
        with LiveSession(creds) as session:
            from google_access import SILENT

            api = client.Client(client.Prod(), session, logger=SILENT)
            api.unassign(endpoint)
        self._save_if_refreshed(vault_id, email, raw, creds)
        self.access.cache = None

    def preflight(self, data):
        with self.db.transaction() as store:
            config = store.settings()
            busy = bool(store.active(Task) or store.active(Session))
            if data.template_id:
                deployments.validate(store.get(Template, data.template_id))
            retry_at = store.retry_at(data.account_id)
        policy = data.policy or config.policy
        validate(policy)
        account, inventory = self.access.read()
        if not account or data.account_id != account.id:
            raise Problem("not_found", 404)
        report = billing.evaluate(
            "colab",
            account,
            len(inventory),
            config,
            policy,
            {},
            busy=busy,
            allow_allocate=self.access.allow_allocate,
        )
        report.retry_at = retry_at
        if retry_at:
            report.allowed = False
            report.blockers = list(dict.fromkeys([*report.blockers, "rate_limited"]))
        return report

    def schedule(self, request, data, *, deadline=None):
        if not self.access.allow_allocate:
            raise Problem("unsupported", 501)
        report = self.preflight(data)

        def create(store):
            if store.active(Task) or store.active(Session):
                raise Problem("conflict", 409)
            if data.template_id:
                deployments.validate(store.get(Template, data.template_id))
            store.check_throttle(data.account_id)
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
                account_id=data.account_id,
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

        return self.db.mutate(request, data, create)

    def control(self, request, id, action):
        if not self.access.allow_allocate:
            raise Problem("unsupported", 501)

        def change(store):
            task = store.get(Task, id)
            if task.status in ("requesting", "reconciling") and action == "cancel":
                # Keep the slot until a delayed assignment is accounted for.
                store.save(CancelIntent(id=task.id))
                return task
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

        return self.db.mutate(request, None, change)

    def release_owned(self, session_id, *, only_if_expired=False):
        with self._release_lock:
            return self._release_once(session_id, only_if_expired)

    def _release_once(self, session_id, only_if_expired):
        with self.db.transaction(True) as store:
            session = store.get(Session, session_id, False)
            owned = store.get(OwnedEndpoint, session_id, False)
            if not session or not owned or session.ownership != "pilot":
                raise Problem("ownership_unknown", 403)
            if session.status == "released":
                return session
            if only_if_expired and not any(
                deadline and deadline <= now()
                for deadline in (session.stop_at, session.claim_by)
            ):
                return session
            if session.status != "releasing":
                if dep := deployments.running(store, session.id):
                    deployments.cancel(store, dep)
                session.status = "releasing"
                store.transition(session, "session.stopping", True)
            if owned.release_retry_at and owned.release_retry_at > now():
                return session
            until = store.retry_at(owned.account_id)
            if until:
                owned.release_retry_at = until
                store.save(owned)
                return session
            owned.release_retry_at = add(now(), 15)
            store.save(owned)
            endpoint = owned.endpoint

        try:
            self._unassign_remote(endpoint, owned.account_id)
        except (
            client.ColabRequestError,
            OSError,
            RefreshError,
            TransportError,
            ValueError,
        ) as exc:
            if (
                isinstance(exc, client.ColabRequestError)
                and exc.response is not None
                and exc.response.status_code == 404
            ):
                pass
            else:
                if isinstance(exc, RefreshError) or (
                    isinstance(exc, client.ColabRequestError)
                    and exc.response is not None
                    and exc.response.status_code == 401
                ):
                    self.access.alert(owned.account_id, "account.auth_expired", True)
                if (
                    isinstance(exc, client.ColabRequestError)
                    and exc.response is not None
                    and exc.response.status_code == 429
                ):
                    with self.db.transaction(True) as store:
                        store.defer(
                            owned.account_id,
                            retry_seconds(exc.response.headers.get("Retry-After"))
                            or 60,
                        )
                raise Problem("provider_unavailable", 503) from None

        with self.db.transaction(True) as store:
            session = store.get(Session, session_id)
            at = now()
            if session.started_at:
                session.uptime_seconds = max(
                    0, int((at - session.started_at).total_seconds())
                )
            session.status = "released"
            session.ended_at = at
            session.claim_by = None
            session.stop_at = None
            return store.transition(session, "session.released", False)

    def manage(self, request, id, action, body=None):
        if not self.access.allow_allocate:
            raise Problem("unsupported", 501)
        account = inventory = None
        if action == "extend":
            cached = self.db.replay(request, body)
            if cached is not None:
                with self.db.transaction() as store:
                    current = store.get(Session, id, False)
                    if not current or current.task_id != cached["task_id"]:
                        return cached
                    return (
                        self._sync_watchdog(id) or current
                        if current.watchdog == "failed" and current.stop_at
                        else current
                    )
            self.access.cache = None
            account, inventory = self.access.read()

        def update(store):
            session = store.get(Session, id, False)
            owned = store.get(OwnedEndpoint, id, False)
            if not session or not owned or session.ownership != "pilot":
                raise Problem("ownership_unknown", 403)
            if action == "stop":
                if session.status not in ("releasing", "released"):
                    if dep := deployments.running(store, id):
                        deployments.cancel(store, dep)
                    session.status = "releasing"
                    store.transition(session, "session.stopping", True)
                return session
            if session.status not in ("unclaimed", "active"):
                raise Problem()
            at = now()
            if (session.stop_at and session.stop_at <= at) or (
                session.claim_by and session.claim_by <= at
            ):
                raise Problem()
            if action == "claim" and session.status == "unclaimed":
                session.status = "active"
                session.claim_by = None
            elif action == "extend" and session.status == "active":
                if (
                    not account
                    or account.id != owned.account_id
                    or account.assignment_count != 1
                    or len(inventory) != 1
                    or inventory[0].id != id
                ):
                    raise Problem("ownership_unknown", 403)
                seconds = remaining_seconds(session, owned, account, store.settings())
                if seconds is None:
                    raise Problem("rate_unknown")
                if (
                    (session.stop_at - at).total_seconds() + body.minutes * 60 > seconds
                    or body.minutes > 525600
                ):
                    raise Problem("low_balance")
                session.stop_at = add(session.stop_at, body.minutes * 60)
                owned.watchdog_extend = True
            else:
                raise Problem()
            mark_sync_needed(session, owned)
            store.save(owned)
            return store.transition(session, "session.updated", True)

        result = self.db.mutate(request, body, update)
        if isinstance(result, dict):
            with self.db.transaction() as store:
                current = store.get(Session, id)
                if current.task_id != result["task_id"]:
                    return result
                result = current
        if action == "stop" and result.status == "releasing":
            return self.release_owned(id)
        if result.watchdog == "failed" and result.stop_at:
            return self._sync_watchdog(id) or result
        return result

    def _reserve(self):
        with self.db.transaction(True) as store:
            at = now()
            session = store.active(Session)
            if session:
                owned = store.get(OwnedEndpoint, session.id, False)
                if not owned or session.ownership != "pilot":
                    auto_schedule.mark_busy_if_pending(store, at)
                    return ("none", None)
                expiring = (
                    session.status == "releasing"
                    or (session.stop_at is not None and session.stop_at <= at)
                    or (session.claim_by is not None and session.claim_by <= at)
                )
                if not expiring:
                    auto_schedule.mark_busy_if_pending(store, at)
                return ("session", (session, owned))
            task = store.active(Task)
            if not task:
                if not self.access.allow_allocate:
                    return ("none", None)
                sched = auto_schedule.load(store)
                window = auto_schedule.pending_window(sched, at)
                if not window:
                    return ("none", None)
                vault_id = store.sql(
                    "SELECT id FROM records WHERE kind='Vault' ORDER BY rowid DESC LIMIT 1"
                ).scalar()
                if not vault_id:
                    auto_schedule.record_outcome(
                        store,
                        window,
                        "skipped_no_account",
                        at=at,
                        error="auth_expired",
                        consume_window=False,
                    )
                    return ("none", None)
                until = store.retry_at(vault_id)
                if until:
                    auto_schedule.record_outcome(
                        store,
                        window,
                        "skipped_error",
                        at=at,
                        error="rate_limited",
                        retry_at=max(
                            until, add(at, auto_schedule.TRANSIENT_BACKOFF_SECONDS)
                        ),
                        consume_window=False,
                    )
                    return ("none", None)
                if sched.template_id:
                    try:
                        deployments.validate(store.get(Template, sched.template_id))
                    except Problem as exc:
                        auto_schedule.record_outcome(
                            store,
                            window,
                            "skipped_blocked",
                            at=at,
                            error=exc.code,
                            consume_window=True,
                        )
                        return ("none", None)
                sched.next_check_at = add(at, 30)
                store.save(sched)
                return ("auto_schedule", (window, vault_id))
            if task.status == "reconciling":
                auto_schedule.mark_busy_if_pending(store, at)
                if store.retry_at(task.account_id) or (
                    task.next_attempt_at and task.next_attempt_at > at
                ):
                    return ("none", None)
                task.next_attempt_at = add(at, 30)
                store.save(task, True)
                return ("reconcile", task)
            if task.status == "requesting":
                auto_schedule.mark_busy_if_pending(store, at)
                pending = store.get(PendingHardware, attempt_id(task), False)
                if pending:
                    if pending.retry_at and pending.retry_at > at:
                        return ("none", None)
                    return ("hardware", (task, pending))
                task.status = "reconciling"
                task.error = "allocation_uncertain"
                record_result(store, task)
                store.transition(task, "task.updated", True)
                return ("none", None)
            if task.deadline <= at:
                finish(store, task, "timed_out", "timeout")
                return ("none", None)
            auto_schedule.mark_busy_if_pending(store, at)
            if task.status == "paused" or (
                task.next_attempt_at and task.next_attempt_at > at
            ):
                return ("none", None)
            until = store.retry_at(task.account_id)
            if until:
                task.next_attempt_at = min(task.deadline, until)
                store.save(task, True)
                return ("none", None)
            return ("task", task)

    def _lookup_attempt(self, task):
        from google_access import SILENT

        vault_id, email, raw, creds = self._credentials()
        if vault_id != task.account_id:
            raise Problem("ownership_unknown", 403)
        with LiveSession(creds) as http:
            api = client.Client(client.Prod(), http, logger=SILENT)
            result = api._get_assignment(
                notebook_hash=UUID(attempt_id(task)),
                variant=client.Variant.GPU,
                accelerator=client.Accelerator(task.current_gpu.value),
            )
        self._save_if_refreshed(vault_id, email, raw, creds)
        return result

    def _reconcile_error(self, task, code):
        with self.db.transaction(True) as store:
            current = store.active(Task)
            if (
                current
                and current.id == task.id
                and current.status == "reconciling"
                and current.error != code
            ):
                current.error = code
                store.transition(current, "task.updated", True)

    async def _reconcile(self, task):
        # Match the original notebook hash, never infer ownership from a GPU name.
        self.access.cache = None
        try:
            account, inventory = await asyncio.to_thread(self.access.read)
        except Problem as exc:
            if exc.code in ("auth_expired", "permission_denied"):
                self._reconcile_error(task, exc.code)
            return
        if not account or account.id != task.account_id:
            return
        try:
            lookup = await asyncio.to_thread(self._lookup_attempt, task)
        except (client.ColabRequestError, RefreshError) as exc:
            if isinstance(exc, RefreshError) or (
                exc.response is not None and exc.response.status_code == 401
            ):
                self.access.alert(task.account_id, "account.auth_expired", True)
                self._reconcile_error(task, "auth_expired")
                return
            if exc.response is not None and exc.response.status_code == 403:
                self._reconcile_error(task, "permission_denied")
                return
            if exc.response is not None and exc.response.status_code == 429:
                with self.db.transaction(True) as store:
                    store.defer(
                        task.account_id,
                        retry_seconds(exc.response.headers.get("Retry-After")) or 60,
                    )
            return
        with self.db.transaction(True) as store:
            current = store.active(Task)
            if not current or current.id != task.id or current.status != "reconciling":
                return
            record = store.get(AttemptRecord, attempt_id(task), False)
            if not record:
                return
            cancelling = store.get(CancelIntent, current.id, False) is not None
            previous_count = record.observed_count
            record.observed_count = len(inventory)
            store.save(record)
            if isinstance(lookup, client.Assignment):
                sid = session_id_for(task.account_id, lookup.endpoint)
                remote = next((s for s in inventory if s.id == sid), None)
                if not remote or not remote.gpu:
                    return
                store.sql(
                    "DELETE FROM records WHERE kind='ReconcileHint' AND id=:id",
                    id=record.id,
                )
                pending = PendingHardware(
                    id=record.id,
                    endpoint=lookup.endpoint,
                    gpu=remote.gpu,
                    allocated_at=record.started_at,
                    release_reason="cancelled" if cancelling else None,
                    balance=account.balance_cu,
                )
                store.save(pending)
                current.status = "requesting"
                current.error = None
                current.next_attempt_at = None
                store.transition(current, "task.updated", True)
            elif (inventory or account.assignment_count) and not (
                cancelling or now() >= current.deadline
            ):
                if current.error != "ownership_unknown":
                    current.error = "ownership_unknown"
                    store.transition(current, "task.updated", True)
                return
            elif (
                (previous_count == len(inventory) == account.assignment_count)
                and record.finished_at
                and now() >= add(record.finished_at, 60)
                and lookup.token
                and lookup.nbh == client.uuid_to_web_safe_base64(UUID(record.id))
                and lookup.acc.upper() == task.current_gpu.value
                and lookup.variant == client.Variant.GPU
            ):
                hint = store.get(ReconcileHint, record.id, False)
                store.sql(
                    "DELETE FROM records WHERE kind='ReconcileHint' AND id=:id",
                    id=record.id,
                )
                if cancelling:
                    finish(store, current, "cancelled")
                elif now() >= current.deadline:
                    finish(store, current, "timed_out", "timeout")
                else:
                    delay = retry_delay(task.policy, task.attempts - 1, None, random())
                    current.status = "waiting"
                    current.error = hint.error if hint else "network_error"
                    current.next_attempt_at = min(current.deadline, add(now(), delay))
                    store.transition(current, "task.updated", True)
                record_result(store, current)
                return
            else:
                return
        await self._verify_hardware(current, pending, lookup.runtime_proxy_info)

    async def _poll_session(self, session, owned):
        if session.status == "releasing":
            if not owned.release_retry_at or owned.release_retry_at <= now():
                await asyncio.to_thread(self.release_owned, session.id)
            return
        at = now()
        should_release = False
        if (session.stop_at and session.stop_at <= at) or (
            session.claim_by and session.claim_by <= at
        ):
            await asyncio.to_thread(
                self.release_owned, session.id, only_if_expired=True
            )
            return
        try:
            account, inventory = await asyncio.to_thread(self.access.read)
        except Problem:
            if session.watchdog != "armed" and (
                not owned.watchdog_retry_at or owned.watchdog_retry_at <= now()
            ):
                await asyncio.to_thread(self._sync_watchdog, session.id)
            return
        if not account or account.id != session.account_id:
            return
        remote_ids = {item.id for item in inventory}
        if session.id not in remote_ids:
            with self.db.transaction(True) as store:
                current = store.get(Session, session.id, False)
                if current and current.status not in ("releasing", "released"):
                    owned = store.get(OwnedEndpoint, session.id)
                    if owned.missing_since is None:
                        owned.missing_since = at
                        store.save(owned)
                        return
                    if at < add(
                        owned.missing_since, 20
                    ) or account.assignment_count != len(inventory):
                        return
                    if dep := deployments.running(store, current.id):
                        deployments.cancel(store, dep)
                    current.status = "released"
                    current.ended_at = at
                    current.claim_by = None
                    current.stop_at = None
                    store.emit("session.disconnected", current.id)
                    store.transition(current, "session.released", False)
            return
        remote_item = next((i for i in inventory if i.id == session.id), None)
        need_watchdog = False
        probe_task_id = None
        pending_dep_id = None
        with self.db.transaction(True) as store:
            current = store.get(Session, session.id, False)
            if not current or current.status in ("releasing", "released"):
                return
            owned = store.get(OwnedEndpoint, session.id)
            if owned.missing_since:
                owned.missing_since = None
                store.save(owned)
            config = store.settings()
            if current.started_at:
                current.uptime_seconds = max(
                    0, int((at - current.started_at).total_seconds())
                )
            if remote_item and remote_item.region and not current.region:
                current.region = remote_item.region
            current.rate = (
                account.rate if account.assignment_count == 1 else unavailable_rate()
            )
            seconds = remaining_seconds(current, owned, account, config)
            if seconds == 0:
                should_release = True
                if dep := deployments.running(store, current.id):
                    deployments.cancel(store, dep)
                current.status = "releasing"
                store.transition(current, "session.stopping", True)
            elif seconds and seconds < (current.stop_at - at).total_seconds():
                current.stop_at = add(at, seconds)
                mark_sync_needed(current, owned)
            store.save(owned)
            need_watchdog = (
                not should_release
                and current.watchdog != "armed"
                and (not owned.watchdog_retry_at or owned.watchdog_retry_at <= at)
            )
            running_dep = deployments.running(store, current.id)
            if running_dep and running_dep.id not in self._deploy_tasks:
                pending_dep_id = running_dep.id
            if (
                not should_release
                and current.status == "active"
                and current.watchdog == "armed"
                and current.stop_at is not None
                and current.stop_at > at
                and (current.claim_by is None or current.claim_by > at)
                and not need_watchdog
                and not running_dep
                and current.id not in self._probe_tasks
                and (owned.next_probe_at is None or owned.next_probe_at <= at)
            ):
                probe_task_id = owned.task_id
            store.save(current, True)
            deadline = min(current.stop_at, current.claim_by or current.stop_at)
            if not should_release and deadline <= at + timedelta(minutes=5):
                limit = deadline.isoformat()
                row = store.sql(
                    "SELECT payload FROM records WHERE kind='Warning' AND id=:id",
                    id=current.id,
                ).scalar()
                if row != limit:
                    store.sql(
                        "INSERT OR REPLACE INTO records(kind,id,payload) VALUES('Warning',:id,:deadline)",
                        id=current.id,
                        deadline=limit,
                    )
                    store.emit("session.stopping", current.id)
        if should_release:
            await asyncio.to_thread(self.release_owned, session.id)
            return
        if need_watchdog:
            await asyncio.to_thread(self._sync_watchdog, session.id)
        if pending_dep_id:
            self._deploy_tasks.add(pending_dep_id)

            async def _run(did):
                try:
                    await asyncio.to_thread(self._execute_deployment_sync, did)
                finally:
                    self._deploy_tasks.discard(did)

            asyncio.create_task(_run(pending_dep_id))
        if probe_task_id:
            self._probe_tasks.add(session.id)

            async def _run_probe(sid, tid):
                try:
                    await asyncio.to_thread(self._keepalive_probe_sync, sid, tid)
                finally:
                    self._probe_tasks.discard(sid)

            asyncio.create_task(_run_probe(session.id, probe_task_id))

    async def _dispatch_task(self, task):
        try:
            account, inventory = await asyncio.to_thread(self.access.read)
        except Problem as exc:
            with self.db.transaction(True) as store:
                current = store.active(Task)
                if not current or current.id != task.id:
                    return
                if exc.status == 429:
                    delay = retry_seconds(exc.retry_after) or 60
                    store.defer(current.account_id, delay)
                    current.status = "waiting"
                    current.error = "rate_limited"
                    current.next_attempt_at = min(current.deadline, add(now(), delay))
                    store.transition(current, "task.updated", True)
                elif exc.code in ("auth_expired", "permission_denied"):
                    finish(store, current, "failed", exc.code)
            return
        with self.db.transaction(True) as store:
            current = store.active(Task)
            if not current or current.id != task.id:
                return
            if not account or account.id != current.account_id:
                finish(store, current, "failed", "auth_expired")
                return
            report = billing.evaluate(
                "colab",
                account,
                len(inventory),
                store.settings(),
                current.policy,
                {},
                allow_allocate=self.access.allow_allocate,
            )
            if not report.allowed:
                if "low_balance" in report.blockers:
                    store.emit("account.low_balance", account.id)
                finish(store, current, "failed", report.blockers[0])
                return
            at = now()
            if current.status not in ("queued", "waiting"):
                return
            if current.deadline <= at:
                finish(store, current, "timed_out", "timeout")
                return
            if current.template_id:
                try:
                    deployments.validate(store.get(Template, current.template_id))
                except Problem as exc:
                    finish(store, current, "failed", exc.code)
                    return
            choices = current.policy.priority
            current.current_gpu = choices[current.attempts % len(choices)].gpu
            current.attempts += 1
            current.next_attempt_at = None
            current.error = None
            current.status = "requesting"
            store.save(
                AttemptRecord(
                    id=attempt_id(current),
                    task_id=current.id,
                    number=current.attempts,
                    gpu=current.current_gpu,
                    status=current.status,
                    started_at=at,
                )
            )
            reserved = store.transition(current, "task.updated", True)

        vault_id, email, raw, creds = await asyncio.to_thread(self._credentials)
        from google_access import SILENT

        with LiveSession(creds) as http:
            api = client.Client(client.Prod(), http, logger=SILENT)
            provider = SingleAttempt(api, attempt_id(reserved), {})
            result = await attempt(
                provider,
                reserved.policy,
                reserved.attempts - 1,
                (reserved.deadline - now()).total_seconds(),
            )
        self.access.cache = None
        if result.allocation:
            pending = PendingHardware(
                id=attempt_id(reserved),
                endpoint=result.allocation.endpoint,
                gpu=result.allocation.gpu,
                allocated_at=now(),
                balance=account.balance_cu,
                vram_mib=result.allocation.vram_mib,
            )
            with self.db.transaction(True) as store:
                store.save(pending)
            await asyncio.to_thread(
                self._save_if_refreshed, vault_id, email, raw, creds
            )
            await self._verify_hardware(reserved, pending, provider.proxy)
            return
        await asyncio.to_thread(self._save_if_refreshed, vault_id, email, raw, creds)
        self._complete_attempt(
            reserved,
            result,
            account.balance_cu,
            reconcile_error=provider.reconcile_error,
        )

    async def _verify_hardware(self, task, pending, proxy=None):
        target = task.policy.priority[(task.attempts - 1) % len(task.policy.priority)]
        floor = max(target.min_vram_mib, task.policy.min_vram_mib)
        sid = session_id_for(task.account_id, pending.endpoint)
        with self.db.transaction() as store:
            settings = store.settings()
            cooldown = store.retry_at(task.account_id)
            if store.get(CancelIntent, task.id, False):
                pending.release_reason = "cancelled"
        cutoff = min(
            task.deadline,
            add(
                pending.allocated_at,
                min(90, settings.run_minutes * 60, settings.claim_minutes * 60),
            ),
        )
        # Allow a completed probe to renew the lease without racing the local watchdog.
        lease_deadline = min(
            task.deadline,
            add(
                pending.allocated_at,
                min(120, settings.run_minutes * 60, settings.claim_minutes * 60),
            ),
        )
        if not pending.release_reason and pending.gpu != target.gpu:
            pending.release_reason = "hardware_mismatch"
        executor = None
        if (
            floor
            and not pending.release_reason
            and pending.vram_mib is None
            and (not cooldown or proxy)
            and now() < cutoff
        ):
            try:
                executor = (
                    colab_exec.RuntimeExecutor(proxy.url, proxy.token)
                    if proxy
                    else await asyncio.to_thread(self._executor, sid)
                )
                if not pending.protected:
                    pending.protected, _ = await asyncio.to_thread(
                        colab_exec.arm_watchdog,
                        executor,
                        sid,
                        lease_deadline.timestamp(),
                        add(
                            pending.allocated_at, settings.run_minutes * 60
                        ).timestamp(),
                    )
                    with self.db.transaction(True) as store:
                        store.save(pending)
                if pending.protected and now() < cutoff:
                    pending.vram_mib = await asyncio.to_thread(
                        colab_exec.probe_vram, executor, pending.gpu.value
                    )
            except Exception:  # noqa: BLE001 - kernel startup errors are transient
                pass
        allocation = Allocation(pending.endpoint, pending.gpu, pending.vram_mib)
        if not pending.release_reason:
            if now() >= task.deadline:
                pending.release_reason = "timeout"
            elif now() >= lease_deadline or (
                now() >= cutoff and pending.vram_mib is None
            ):
                pending.release_reason = "provider_unavailable"
            elif floor and pending.vram_mib is None:
                pending.retry_at = min(cutoff, add(now(), 10))
                with self.db.transaction(True) as store:
                    store.save(pending)
                return
            elif floor and pending.vram_mib < floor:
                pending.release_reason = "hardware_mismatch"
            elif pending.protected:
                expires = add(
                    pending.allocated_at,
                    min(settings.claim_minutes, settings.run_minutes) * 60,
                )
                try:
                    ok, _ = await asyncio.to_thread(
                        colab_exec.renew_watchdog, executor, sid, expires.timestamp()
                    )
                except Exception:  # noqa: BLE001 - do not accept an expiring runtime
                    ok = False
                if not ok or now() >= lease_deadline:
                    pending.release_reason = "provider_unavailable"
            if not pending.release_reason:
                self._complete_attempt(
                    task,
                    Result("succeeded", allocation=allocation),
                    pending.balance,
                    pending,
                )
                return

        # Persist the decision before the remote side effect. Never re-admit this endpoint.
        with self.db.transaction(True) as store:
            until = store.retry_at(task.account_id)
            if until:
                pending.retry_at = until
                store.save(pending)
                task.error = "rate_limited"
                task.next_attempt_at = until
                store.transition(task, "task.updated", True)
                return
        self._defer_hardware(pending, 30)
        try:
            if not pending.release_acknowledged:
                try:
                    await asyncio.to_thread(
                        self._unassign_remote, pending.endpoint, task.account_id
                    )
                except client.ColabRequestError as exc:
                    if exc.response is None or exc.response.status_code != 404:
                        raise
                pending.release_acknowledged = True
                self._defer_hardware(pending, 30)
            self.access.cache = None
            account, inventory = await asyncio.to_thread(self.access.read)
            if not account or account.id != task.account_id:
                return
            if any(s.id == sid for s in inventory):
                pending.release_acknowledged = False
                self._defer_hardware(pending, 30)
                return
        except (client.ColabRequestError, RefreshError) as exc:
            if isinstance(exc, RefreshError) or (
                exc.response is not None and exc.response.status_code == 401
            ):
                self.access.alert(task.account_id, "account.auth_expired", True)
                return
            if exc.response is not None and exc.response.status_code == 429:
                delay = retry_seconds(exc.response.headers.get("Retry-After")) or 60
                with self.db.transaction(True) as store:
                    store.defer(task.account_id, delay)
            return
        except (Problem, OSError, TransportError, ValueError):
            return
        reason = pending.release_reason
        if reason == "cancelled":
            result = Result("cancelled", allocation=allocation)
        elif reason == "hardware_mismatch":
            delay = retry_delay(task.policy, task.attempts - 1, None, random())
            result = Result("waiting", reason, delay=delay, allocation=allocation)
        else:
            result = Result("failed", reason, allocation=allocation)
        self._complete_attempt(task, result, pending.balance, pending)

    def _defer_hardware(self, pending, seconds):
        pending.retry_at = add(now(), seconds)
        with self.db.transaction(True) as store:
            store.save(pending)

    def _complete_attempt(
        self, reserved, result, balance, pending=None, reconcile_error=None
    ):
        with self.db.transaction(True) as store:
            current = store.active(Task)
            if (
                not current
                or current.id != reserved.id
                or current.status != "requesting"
                or current.attempts != reserved.attempts
            ):
                return
            at = now()
            if result.error == "rate_limited" or result.retry_after is not None:
                store.defer(current.account_id, result.retry_after or 60)
            if store.get(CancelIntent, current.id, False) and result.state not in (
                "cancelled",
                "reconciling",
            ):
                if pending and result.state == "succeeded":
                    pending.release_reason = "cancelled"
                    pending.retry_at = None
                    store.save(pending)
                    return
                result = Result("cancelled", allocation=result.allocation)
            if pending:
                store.sql(
                    "DELETE FROM records WHERE kind='PendingHardware' AND id=:id",
                    id=pending.id,
                )
            if result.state == "cancelled":
                finish(store, current, "cancelled")
            elif result.state == "reconciling":
                if reconcile_error and reconcile_error != ErrorCode.NETWORK_ERROR:
                    store.save(
                        ReconcileHint(id=attempt_id(current), error=reconcile_error)
                    )
                current.next_attempt_at = add(at, 30)
                current.status = "reconciling"
                current.error = result.error
                store.transition(current, "task.updated", True)
            elif (
                at >= current.deadline and result.state != "succeeded"
            ) or result.state == "timed_out":
                finish(store, current, "timed_out", "timeout")
            elif result.state == "failed":
                finish(store, current, "failed", result.error)
            elif result.state != "succeeded":
                current.status = result.state
                current.error = result.error
                current.next_attempt_at = (
                    min(current.deadline, add(at, result.delay))
                    if result.delay
                    else None
                )
                store.transition(current, "task.updated", True)
            else:
                config = store.settings()
                at = pending.allocated_at if pending else at
                sid = session_id_for(current.account_id, result.allocation.endpoint)
                current.session_id = sid
                finish(store, current, "succeeded")
                store.save(
                    OwnedEndpoint(
                        id=sid,
                        account_id=current.account_id,
                        endpoint=result.allocation.endpoint,
                        task_id=current.id,
                        start_balance_cu=balance,
                    )
                )
                session = Session(
                    id=sid,
                    task_id=current.id,
                    account_id=current.account_id,
                    ownership="pilot",
                    status="unclaimed",
                    gpu=result.allocation.gpu,
                    region=None,
                    metrics=empty_metrics(),
                    rate=unavailable_rate(),
                    estimated_cu=0.0,
                    started_at=at,
                    uptime_seconds=0,
                    claim_by=add(at, config.claim_minutes * 60),
                    stop_at=add(at, config.run_minutes * 60),
                    ended_at=None,
                    watchdog="armed"
                    if pending and pending.protected
                    else "unavailable",
                    access="unavailable",
                )
                store.transition(session, "session.updated", True)
                if current.template_id:
                    try:
                        with store.conn.begin_nested():
                            self._create_deployment(
                                store, sid, current.template_id, automatic=True
                            )
                    except Exception:  # noqa: BLE001 - preserve ownership on deployment failure
                        store.emit("deployment.failed", sid)
                        if config.release_on_deploy_failure:
                            session.status = "releasing"
                            store.transition(session, "session.stopping", True)
            record_result(store, current, result)

    async def _trigger_auto_schedule(self, window, vault_id):
        if not self.access.allow_allocate:
            return
        self.access.cache = None
        try:
            account, inventory = await asyncio.to_thread(self.access.read)
        except Problem as exc:
            transient = exc.code in auto_schedule.TRANSIENT_ERRORS
            with self.db.transaction(True) as store:
                at_err = now()
                sched = auto_schedule.load(store)
                if not sched.enabled:
                    return
                current, _ = auto_schedule.evaluate_windows(sched, at_err)
                if (
                    not current
                    or current.key != window.key
                    or auto_schedule.is_window_consumed(sched, current)
                ):
                    return
                retry_until = None
                if exc.code == "rate_limited":
                    stored = store.retry_at(vault_id)
                    floor = add(at_err, auto_schedule.TRANSIENT_BACKOFF_SECONDS)
                    retry_until = max(stored, floor) if stored else floor
                auto_schedule.record_outcome(
                    store,
                    window,
                    "skipped_error" if transient else "skipped_blocked",
                    at=at_err,
                    error=exc.code,
                    retry_at=retry_until,
                    consume_window=not transient,
                )
            return
        low_balance_alert = False
        with self.db.transaction(True) as store:
            at = now()
            sched = auto_schedule.load(store)
            if not sched.enabled:
                return
            current, _ = auto_schedule.evaluate_windows(sched, at)
            if (
                not current
                or current.key != window.key
                or auto_schedule.is_window_consumed(sched, current)
            ):
                return
            if (current.end - at).total_seconds() < auto_schedule.MIN_REMAINING_SECONDS:
                return
            if store.active(Task) or store.active(Session):
                auto_schedule.record_outcome(
                    store,
                    window,
                    "skipped_busy",
                    at=at,
                    error="conflict",
                    consume_window=True,
                )
                return
            live_vault = store.sql(
                "SELECT id FROM records WHERE kind='Vault' ORDER BY rowid DESC LIMIT 1"
            ).scalar()
            if not account or account.id != vault_id or live_vault != vault_id:
                auto_schedule.record_outcome(
                    store,
                    window,
                    "skipped_no_account",
                    at=at,
                    error="auth_expired",
                    consume_window=False,
                )
                return
            if until := store.retry_at(account.id):
                auto_schedule.record_outcome(
                    store,
                    window,
                    "skipped_error",
                    at=at,
                    error="rate_limited",
                    retry_at=max(
                        until, add(at, auto_schedule.TRANSIENT_BACKOFF_SECONDS)
                    ),
                    consume_window=False,
                )
                return
            if sched.template_id:
                try:
                    deployments.validate(store.get(Template, sched.template_id))
                except Problem as exc:
                    auto_schedule.record_outcome(
                        store,
                        window,
                        "skipped_blocked",
                        at=at,
                        error=exc.code,
                        consume_window=True,
                    )
                    return
            config = store.settings()
            policy = (sched.policy or config.policy).model_copy(deep=True)
            try:
                validate(policy)
            except Problem as exc:
                auto_schedule.record_outcome(
                    store,
                    window,
                    "skipped_blocked",
                    at=at,
                    error=exc.code,
                    consume_window=True,
                )
                return
            report = billing.evaluate(
                "colab",
                account,
                len(inventory),
                config,
                policy,
                {},
                busy=False,
                allow_allocate=self.access.allow_allocate,
            )
            if not report.allowed:
                code = report.blockers[0]
                low_balance_alert = "low_balance" in report.blockers
                transient = code in auto_schedule.TRANSIENT_ERRORS
                outcome = (
                    "skipped_busy"
                    if code == "conflict"
                    else "skipped_error"
                    if transient
                    else "skipped_blocked"
                )
                auto_schedule.record_outcome(
                    store,
                    window,
                    outcome,
                    at=at,
                    error=code,
                    consume_window=not transient,
                )
            else:
                policy.max_wait_seconds = ceil((window.end - at).total_seconds())
                task = Task(
                    id=uuid4().hex,
                    account_id=account.id,
                    policy=policy,
                    template_id=sched.template_id,
                    status="queued",
                    created_at=at,
                    deadline=window.end,
                    next_attempt_at=at,
                    attempts=0,
                    current_gpu=None,
                    session_id=None,
                    error=None,
                    finished_at=None,
                )
                created = store.transition(task, "task.started", True, "auto_schedule")
                auto_schedule.record_outcome(
                    store,
                    window,
                    "triggered",
                    at=at,
                    task_id=created.id,
                    consume_window=True,
                )
        if low_balance_alert:
            self.access.alert(account.id, "account.low_balance", True)

    async def tick(self):
        kind, payload = await asyncio.to_thread(self._reserve)
        if kind == "session":
            await self._poll_session(*payload)
        elif kind == "reconcile":
            await self._reconcile(payload)
        elif kind == "hardware":
            await self._verify_hardware(*payload)
        elif kind == "task":
            await self._dispatch_task(payload)
        elif kind == "auto_schedule":
            await self._trigger_auto_schedule(*payload)

    async def worker(self):
        while True:
            try:
                await self.tick()
            except Exception as exc:  # noqa: BLE001 - retain the supervisor, redact exception text
                logging.getLogger(__name__).error(
                    "Scheduler tick failed (%s)", type(exc).__name__
                )
                await asyncio.sleep(10)
            else:
                await asyncio.sleep(2)
