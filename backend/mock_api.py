from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime

import runtime as rt
import templates
from analytics import aggregate, resolve_timezone
from models import (
    AttemptRecord,
    Deployment,
    Extend,
    Gpu,
    History,
    Log,
    Schedule,
    Session,
    SessionState,
    Task,
    TaskState,
)
from storage import Problem, now


class Page:
    def __init__(
        self, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)
    ):
        self.limit = limit
        self.offset = offset

    def __call__(self, items):
        return {
            "total": len(items),
            "items": items[self.offset : self.offset + self.limit],
        }


Pagination = Annotated[Page, Depends()]


class Period:
    def __init__(
        self,
        start: AwareDatetime | None = Query(None, alias="from"),
        to: AwareDatetime | None = None,
    ):
        if start and to and start >= to:
            raise Problem("invalid_request", 422)
        self.start = start
        self.end = to

    def __call__(self, at):
        return (not self.start or at >= self.start) and (not self.end or at < self.end)


Window = Annotated[Period, Depends()]


def mount_readonly(api, db, *, session_exists=None):
    @api.get("/scheduler/tasks/{id}/attempts")
    def attempts(id: str, page: Pagination):
        with db.transaction() as store:
            store.get(Task, id)
            clause = "FROM records WHERE kind='AttemptRecord' AND json_extract(payload,'$.task_id')=:id"
            total = store.sql("SELECT count(*) " + clause, id=id).scalar()
            rows = store.sql(
                "SELECT payload "
                + clause
                + " ORDER BY rowid DESC LIMIT :limit OFFSET :offset",
                id=id,
                limit=page.limit,
                offset=page.offset,
            )
            return {
                "total": total,
                "items": [
                    AttemptRecord.model_validate_json(raw) for raw in rows.scalars()
                ],
            }

    @api.get("/scheduler/tasks")
    def tasks(page: Pagination, status: TaskState | None = None):
        with db.transaction() as store:
            return page(
                [t for t in store.all(Task) if not status or t.status == status]
            )

    @api.get("/scheduler/tasks/{id}")
    def task(id: str):
        with db.transaction() as store:
            return store.get(Task, id)

    @api.get("/sessions/{id}/logs")
    @api.get("/scheduler/tasks/{id}/logs")
    @api.get("/deployments/{id}/logs")
    def record_logs(request: Request, id: str, page: Pagination, period: Window):
        with db.transaction() as store:
            model = (
                Task
                if "/scheduler/" in request.url.path
                else Session
                if "/sessions/" in request.url.path
                else Deployment
            )
            if model is Session:
                if not store.get(Session, id, False):
                    if session_exists and session_exists(id):
                        return {"total": 0, "items": []}
                    raise Problem("not_found", 404)
            else:
                store.get(model, id)
            where = """ FROM records WHERE kind='Log' AND json_extract(payload,'$.resource_id')=:id"""
            params = {"id": id}
            for op, key, value in [
                (">=", "start", period.start),
                ("<", "end", period.end),
            ]:
                if value:
                    where += f" AND julianday(json_extract(payload,'$.at')) {op} julianday(:{key})"
                    params[key] = value.isoformat()
            total = store.sql("SELECT count(*)" + where, **params).scalar()
            rows = store.sql(
                "SELECT payload"
                + where
                + " ORDER BY rowid DESC LIMIT :limit OFFSET :offset",
                **params,
                limit=page.limit,
                offset=page.offset,
            ).scalars()
            return {
                "total": total,
                "items": [Log.model_validate_json(row) for row in rows],
            }

    @api.get("/history")
    def history(
        page: Pagination,
        period: Window,
        gpu: Gpu | None = None,
        status: TaskState | None = None,
    ):
        with db.transaction() as store:
            items = []
            at = now()
            for t in store.all(Task):
                if (
                    not period(t.created_at)
                    or (gpu and t.policy.priority[0].gpu != gpu)
                    or (status and t.status != status)
                ):
                    continue
                s = (
                    rt.snapshot(store.get(Session, t.session_id), at)
                    if t.session_id
                    else None
                )
                items.append(
                    History(
                        task=t,
                        session=s,
                        measured_cu=None,
                        wait_seconds=max(
                            0,
                            int(((t.finished_at or at) - t.created_at).total_seconds()),
                        ),
                    )
                )
            return page(items)

    class AnalyticsPage(Page):
        def __init__(
            self, limit: int = Query(20, ge=1, le=168), offset: int = Query(0, ge=0)
        ):
            super().__init__(limit, offset)

    @api.get("/analytics")
    def analytics(
        page: Annotated[AnalyticsPage, Depends()],
        period: Window,
        group_by: Literal["gpu", "day", "hour", "month", "weekday_hour"] = "gpu",
        metric: Literal["tasks", "attempts"] = "tasks",
        timezone: str = Query("UTC", min_length=1, max_length=64),
        gpu: Gpu | None = None,
    ):
        try:
            resolve_timezone(timezone)
        except ValueError:
            raise Problem("invalid_request", 422) from None
        with db.transaction() as store:
            return page(aggregate(store, period, group_by, metric, timezone, gpu))


def router(db):
    api = APIRouter(prefix="/api/v1")

    @api.get("/accounts")
    def accounts(page: Pagination):
        with db.transaction() as store:
            return page([rt.account(store)])

    @api.get("/accounts/{id}")
    def account(id: str):
        if id != "mock":
            raise Problem("not_found", 404)
        with db.transaction() as store:
            return rt.account(store)

    @api.get("/gpus")
    def gpus(page: Pagination, account_id: str | None = None):
        if account_id not in ("mock", None):
            raise Problem("not_found", 404)
        return page(rt.hardware())

    @api.post("/scheduler/preflight")
    def preflight(data: Schedule):
        with db.transaction() as store:
            return rt.preflight(store, data)

    @api.post("/scheduler/tasks")
    def schedule(request: Request, data: Schedule):
        return db.mutate(request, data, lambda s: rt.schedule(s, data))

    @api.post("/scheduler/tasks/{id}/pause")
    @api.post("/scheduler/tasks/{id}/resume")
    @api.post("/scheduler/tasks/{id}/cancel")
    def control(request: Request, id: str):
        action = request.url.path.split("/")[-1]
        return db.mutate(request, None, lambda s: rt.control(s, id, action))

    @api.get("/sessions")
    def sessions(page: Pagination, status: SessionState | None = None):
        with db.transaction() as store:
            return page(
                [
                    rt.snapshot(s, now())
                    for s in store.all(Session)
                    if not status or s.status == status
                ]
            )

    @api.get("/sessions/{id}")
    def session(id: str):
        with db.transaction() as store:
            return rt.snapshot(store.get(Session, id), now())

    @api.get("/sessions/{id}/metrics")
    def metrics(id: str):
        return session(id).metrics

    @api.post("/sessions/{id}/claim")
    @api.post("/sessions/{id}/stop")
    def manage(request: Request, id: str):
        action = request.url.path.split("/")[-1]
        return db.mutate(request, None, lambda s: rt.manage(s, id, action))

    @api.post("/sessions/{id}/extend")
    def extend(request: Request, id: str, data: Extend):
        return db.mutate(request, data, lambda s: rt.manage(s, id, "extend", data))

    mount_readonly(api, db)
    templates.mount(api, db, Pagination)
    return api
