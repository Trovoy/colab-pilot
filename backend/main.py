import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from secrets import compare_digest
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

import auto_schedule
import deployments
import mock_api
import runtime
import stream
import telemetry
import web_auth
from contract import VERSION, paths
from models import (
    AutoSchedule,
    AutoScheduleInput,
    Dashboard,
    Error,
    Health,
    Kind,
    Session,
    Settings,
    Task,
    Telegram,
    Toggle,
)
from plugin_schemas import catalog
from storage import Database, Problem, now


def create_app(token: str | None = None, *, mode=None, data_dir=None, run_worker=True):
    secret = token if token is not None else os.environ.get("PILOT_TOKEN", "")
    if len(secret) < 32 or not secret.isascii() or not secret.isalnum():
        raise ValueError("PILOT_TOKEN must contain at least 32 ASCII letters or digits")
    mode = mode or os.getenv("PILOT_PROVIDER", "disabled")
    if mode not in ("disabled", "mock", "colab"):
        raise ValueError("Unsupported provider")
    db = (
        Database(
            Path(data_dir or os.getenv("PILOT_DATA_DIR", "data")) / f"{mode}.sqlite"
        )
        if mode != "disabled"
        else None
    )

    access = None
    bot = None
    if mode == "colab":
        import google_access

        allow_allocate = os.getenv("PILOT_COLAB_ALLOW_ALLOCATE", "").lower() in {
            "1",
            "true",
            "yes",
        }
        try:
            access = google_access.GoogleAccess(
                db, os.getenv("PILOT_KEY_FILE"), allow_allocate=allow_allocate
            )
        except (ValueError, OSError):
            db.engine.dispose()
            raise
    if db:
        from telegram_bot import TelegramService

        bot = TelegramService(db, access)

    @asynccontextmanager
    async def lifespan(app):
        job = (
            asyncio.create_task(runtime.worker(db, None))
            if mode == "mock" and run_worker
            else asyncio.create_task(access.runtime.worker())
            if access and access.allow_allocate and run_worker
            else None
        )
        app.state.job = job
        polling = (
            asyncio.create_task(bot.run())
            if bot and bot.configured and run_worker
            else None
        )
        app.state.polling = polling
        try:
            yield
        finally:
            for work in (job, polling):
                if work:
                    work.cancel()
                    with suppress(asyncio.CancelledError):
                        await work
            if db:
                db.engine.dispose()

    app = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)

    def failure(request, status, code, delay=None):
        error = Error(
            request_id=request.state.request_id,
            code=code,
            message=code,
            retry_after_seconds=delay,
        )
        return JSONResponse(error.model_dump(), status_code=status)

    app.state.db = db
    app.state.bot = bot
    app.state.polling = None

    app.state.job = None
    auth_svc = web_auth.WebAuth(db, secret, os.getenv("PILOT_ORIGIN"))
    app.state.auth = auth_svc

    @app.exception_handler(Problem)
    async def problem(request, exc):
        delay = None
        if exc.status == 429:
            from colab_attempt import retry_seconds

            delay = retry_seconds(exc.retry_after)
            if delay is None:
                delay = 60
        response = failure(request, exc.status, exc.code, delay)
        if delay is not None:
            response.headers["Retry-After"] = str(delay)
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return failure(request, 422, "invalid_request")

    @app.middleware("http")
    async def secure(request: Request, call_next):
        request.state.request_id = uuid4().hex
        is_public = request.url.path in web_auth.PUBLIC_AUTH_PATHS
        bearer_ok = compare_digest(
            request.headers.get("authorization", "").encode(),
            f"Bearer {secret}".encode(),
        )
        cookie_ok = auth_svc.verify_cookie(request.cookies.get(web_auth.COOKIE_NAME))
        origin = request.headers.get("origin")
        if (
            request.method not in {"GET", "HEAD"}
            and not bearer_ok
            and (
                (origin is not None and origin != auth_svc.origin)
                or request.headers.get("sec-fetch-site") == "cross-site"
            )
        ):
            response = failure(request, 403, "forbidden")
        elif not is_public and not (bearer_ok or cookie_ok):
            response = failure(request, 401, "unauthorized")
            response.headers["WWW-Authenticate"] = "Bearer"
        elif (
            request.method not in {"GET", "HEAD"}
            and not is_public
            and not request.url.path.startswith("/api/v1/auth/passkey")
            and not 16 <= len(request.headers.get("idempotency-key", "")) <= 128
        ):
            response = failure(request, 400, "invalid_request")
        else:
            try:
                response = await call_next(request)
            except Exception:  # noqa: BLE001 - never expose provider errors to clients
                response = failure(request, 500, "internal_error")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return failure(
            request,
            exc.status_code,
            "not_found" if exc.status_code == 404 else "invalid_request",
        )

    @app.get("/api/v1/system/health")
    async def health() -> Health:
        job = app.state.job
        return Health(
            status="degraded"
            if any(w and w.done() for w in (job, app.state.polling))
            else "ok",
            version=VERSION,
            provider=mode,
        )

    @app.get("/api/v1/dashboard")
    async def dashboard() -> Dashboard:
        if db:
            info = await health()
            if access:
                account, _ = await asyncio.to_thread(access.read)

                def read_local():
                    with db.transaction() as store:
                        return (
                            store.active(Task),
                            store.active(Session),
                            deployments.latest(store),
                        )

                active_task, active_session, last_dep = await asyncio.to_thread(
                    read_local
                )
                return Dashboard(
                    health=info,
                    account=account,
                    task=active_task,
                    session=telemetry.enrich(runtime.snapshot(active_session, now()))
                    if active_session
                    else None,
                    last_deployment=last_dep,
                )

            def read():
                with db.transaction() as store:
                    return Dashboard(
                        health=info,
                        account=runtime.account(store),
                        task=store.active(Task),
                        session=runtime.snapshot(store.active(Session), now()),
                        last_deployment=deployments.latest(store),
                    )

            return await asyncio.to_thread(read)
        return Dashboard(
            health=await health(),
            account=None,
            task=None,
            session=None,
            last_deployment=None,
        )

    @app.get("/api/v1/settings")
    def settings() -> Settings:
        if db:
            with db.transaction() as store:
                return store.settings()
        return Settings()

    @app.get("/api/v1/scheduler/schedule")
    def scheduler_schedule() -> AutoSchedule:
        if db:
            with db.transaction() as store:
                return auto_schedule.view(auto_schedule.load(store), now())
        return AutoSchedule()

    @app.get("/api/v1/plugins/schemas")
    def schemas(page: mock_api.Pagination, kind: Kind | None = None):
        return page(
            catalog(mode, kind, allow_allocate=bool(access and access.allow_allocate))
        )

    @app.get("/api/v1/telegram")
    def telegram() -> Telegram:
        if bot:
            return bot.status()
        return Telegram(configured=False, enabled=False, connected=False)

    if db:

        @app.put("/api/v1/settings")
        def update_settings(request: Request, data: Settings):
            def update(store):
                active_task = store.active(Task)
                active_session = store.active(Session)
                if active_task or active_session:
                    current = store.settings()
                    only_raised_session_cu = (
                        not active_task
                        and active_session is not None
                        and active_session.status == "active"
                        and data.max_session_cu > current.max_session_cu
                        and data.model_copy(
                            update={"max_session_cu": current.max_session_cu}
                        )
                        == current
                    )
                    if not only_raised_session_cu:
                        raise Problem()
                runtime.validate(data.policy)
                runtime.add(now(), max(data.claim_minutes, data.run_minutes) * 60)
                store.emit("settings.updated")
                return store.save(data)

            return db.mutate(request, data, update)

        @app.put("/api/v1/scheduler/schedule")
        def update_scheduler_schedule(request: Request, data: AutoScheduleInput):
            allow_enable = not access or access.allow_allocate
            return db.mutate(
                request,
                data,
                lambda store: auto_schedule.save_input(
                    store, data, allow_enable=allow_enable
                ),
            )

    if bot:

        @app.post("/api/v1/telegram/test")
        async def test_push(request: Request):
            return await bot.test_push(request)

        @app.put("/api/v1/telegram")
        def toggle(request: Request, data: Toggle):
            return bot.toggle(request, data)

    async def unsupported(request: Request):
        return failure(request, 501, "unsupported")

    implemented = {
        (route.path, method) for route in app.routes for method in route.methods
    }
    auth_router = web_auth.router(auth_svc)
    implemented.update((r.path, m) for r in auth_router.routes for m in r.methods)
    app.include_router(auth_router)
    if db:
        api = google_access.router(access) if access else mock_api.router(db)
        implemented.update((r.path, m) for r in api.routes for m in r.methods)
        app.include_router(api)
        stream.mount(app, db, secret, os.getenv("PILOT_ORIGIN"), auth_svc)
    for path, operations in paths.items():
        for method in operations:
            if (path, method.upper()) not in implemented:
                app.add_api_route(path, unsupported, methods=[method.upper()])
    return app
