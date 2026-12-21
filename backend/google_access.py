"""Read-only Colab integration. No assignment, execution or release methods."""

import hashlib
import json
import logging
import threading
from datetime import timedelta
from importlib.resources import files
from pathlib import Path
from time import monotonic
from uuid import uuid4

import requests
from colab_cli import auth, client
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Request
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from oauthlib.oauth2 import OAuth2Error
from pydantic import BaseModel, ValidationError

import templates
from colab_attempt import retry_seconds
from colab_exec import parse_region
from colab_runtime import ColabRuntime
from mock_api import Pagination, mount_readonly
from models import (
    Account,
    Ack,
    Exchange,
    Extend,
    Gpu,
    Hardware,
    Metrics,
    OAuth,
    Rate,
    Schedule,
    Session,
    SessionState,
    Task,
)
from storage import Problem, now
from telemetry import enrich

SCOPES = [
    s
    for s in auth.PUBLIC_SCOPES
    if s == "openid" or s.endswith(("/userinfo.email", "/colaboratory"))
]
SILENT = logging.Logger("pilot.colab.silent")
SILENT.disabled = True


class Vault(BaseModel):
    id: str
    ciphertext: str


def unavailable():
    return Rate(source="unavailable", cu_per_hour=None, observed_at=None)


def remote_session(account_id, item):
    identifier = hashlib.sha256(f"{account_id}/{item.endpoint}".encode()).hexdigest()[
        :32
    ]
    gpu = item.accelerator.value
    return Session(
        id=identifier,
        account_id=account_id,
        task_id=None,
        ownership="external",
        status="unknown",
        gpu=gpu if gpu in Gpu else None,
        region=parse_region(getattr(item.runtime_proxy_info, "url", None)),
        metrics=Metrics(**dict.fromkeys(Metrics.model_fields.keys() - {"source"})),
        rate=unavailable(),
        estimated_cu=None,
        started_at=None,
        uptime_seconds=None,
        claim_by=None,
        stop_at=None,
        ended_at=None,
        watchdog="unavailable",
        access="unavailable",
    )


class ReadSession(AuthorizedSession):
    def request(self, method, url, **kwargs):
        if method != "GET" or url not in {
            "https://openidconnect.googleapis.com/v1/userinfo",
            "https://colab.research.google.com/tun/m/ccu-info",
            "https://colab.research.google.com/tun/m/assignments",
        }:
            raise Problem("forbidden", 403)
        kwargs.update(timeout=15, allow_redirects=False)
        return super().request(method, url, **kwargs)


def start_flow():
    config = json.loads(
        files("colab_cli").joinpath("oauth_config.json").read_text(encoding="utf8")
    )
    flow = InstalledAppFlow.from_client_config(
        config, SCOPES, autogenerate_code_verifier=True
    )
    flow.redirect_uri = auth.REMOTE_REDIRECT_URI
    url, _ = flow.authorization_url(prompt="consent", token_usage="remote")
    return flow, OAuth(
        flow_id=uuid4().hex,
        authorization_url=url,
        expires_at=now() + timedelta(minutes=5),
    )


def exchange(flow, code):
    flow.oauth2session.scope = None
    token = flow.fetch_token(code=code, timeout=15)
    flow.oauth2session.scope = token.get("scope")
    creds = flow.credentials
    if not creds.refresh_token:
        raise Problem("auth_expired", 403)
    return creds


def translate(exc):
    if isinstance(exc, (RefreshError, OAuth2Error)):
        return Problem("auth_expired", 403)
    if isinstance(exc, client.ColabRequestError):
        status = exc.response.status_code
        if status == 401:
            return Problem("auth_expired", 403)
        if status == 403:
            return Problem("permission_denied", 403)
        if status == 429:
            problem = Problem("rate_limited", 429)
            problem.retry_after = exc.response.headers.get("Retry-After", "60")
            return problem
    if isinstance(exc, (requests.RequestException, TransportError)):
        return Problem("network_error", 503)
    return Problem("provider_unavailable", 503)


class GoogleAccess:
    def __init__(self, db, key_file, *, allow_allocate=False):
        if not key_file:
            raise ValueError("PILOT_KEY_FILE is required for colab mode")
        for name in (
            "requests_oauthlib.oauth2_session",
            "oauthlib.oauth2.rfc6749.clients.base",
            "google.auth.transport.requests",
            "urllib3.connectionpool",
        ):
            logging.getLogger(name).setLevel(logging.WARNING)
        self.cipher = Fernet(Path(key_file).read_bytes().strip())
        self.db = db
        self.allow_allocate = allow_allocate
        self.runtime = ColabRuntime(self)
        self.lock = threading.RLock()
        self.flow = None
        self.cache = None
        self._proxies: dict[str, tuple[str, str]] = {}

        self.alerts = set()
        saved = self.vault()
        if saved:
            try:
                self.cipher.decrypt(saved.ciphertext.encode())
            except InvalidToken:
                raise ValueError(
                    "Cannot open stored Google credentials with PILOT_KEY_FILE"
                ) from None

    def vault(self):
        with self.db.transaction() as s:
            rows = s.all(Vault)
            return rows[0] if rows else None

    def seal(self, id, creds, email):
        data = json.dumps([creds.to_json(), email]).encode()
        return Vault(id=id, ciphertext=self.cipher.encrypt(data).decode())

    def start(self, request):
        with self.lock:
            key = request.headers["idempotency-key"]
            if self.flow and self.flow[2].expires_at > now() and self.flow[0] == key:
                return self.flow[2]
            self.db.reserve(request, None)
            flow, auth_info = start_flow()
            self.flow = (key, flow, auth_info)
            return auth_info

    def complete(self, request, data):
        with self.lock:
            if not self.flow or self.flow[2].flow_id != data.flow_id:

                def reject(_):
                    raise Problem("invalid_request", 422)

                return self.db.mutate(request, data, reject)
            cached = self.db.reserve(request, data)
            if cached is not None:
                return cached
            _, flow, info = self.flow
            self.flow = None
            if info.expires_at <= now():
                raise Problem("auth_expired", 403)
            try:
                creds = exchange(flow, data.code)
                with ReadSession(creds) as session:
                    result = session.get(
                        "https://openidconnect.googleapis.com/v1/userinfo"
                    )
                    result.raise_for_status()
                    profile = result.json()
                    identifier = hashlib.sha256(profile["sub"].encode()).hexdigest()[
                        :32
                    ]
                    email = profile.get("email")
            except (
                OAuth2Error,
                requests.RequestException,
                RefreshError,
                TransportError,
                ValueError,
                KeyError,
            ) as e:
                raise translate(e) from None

            def save(s):
                if any(v.id != identifier for v in s.all(Vault)):
                    raise Problem()
                s.save(self.seal(identifier, creds, email))
                return Account(
                    id=identifier,
                    email=None,
                    status="connected",
                    balance_cu=None,
                    rate=unavailable(),
                    assignment_count=None,
                    sampled_at=None,
                )

            self.cache = None
            return self.db.mutate(request, data, save, finalize=True)

    def logout(self, request, id):
        with self.lock:

            def remove(s):
                if s.active(Task) or s.active(Session):
                    raise Problem()
                s.get(Vault, id)
                s.sql("DELETE FROM records WHERE kind='Vault' AND id=:id", id=id)
                return Ack(id=id, ok=True)

            result = self.db.mutate(request, None, remove)
            self.cache = self.flow = None
            self.alerts.clear()
            return result

    def alert(self, identifier, event, active):
        if not active:
            self.alerts.discard(event)
        elif event not in self.alerts:
            with self.db.transaction(True) as store:
                store.emit(event, identifier)
            self.alerts.add(event)

    def proxy_for(self, session_id):
        with self.lock:
            return self._proxies.get(session_id)

    def read(self):
        with self.lock:
            if self.cache and monotonic() < self.cache[0]:
                return self.cache[1]
            vault = self.vault()
            if not vault:
                return None, []
            with self.db.transaction() as store:
                store.check_throttle(vault.id)
            try:
                raw, email = json.loads(self.cipher.decrypt(vault.ciphertext.encode()))
                creds = Credentials.from_authorized_user_info(json.loads(raw))
                with ReadSession(creds) as session:
                    api = client.Client(client.Prod(), session, logger=SILENT)
                    usage = api.get_consumption_user_info()
                    raw_assignments = api.list_assignments()
                    sessions = [remote_session(vault.id, a) for a in raw_assignments]
                    proxies = {}
                    for a, s in zip(raw_assignments, sessions, strict=True):
                        info = getattr(a, "runtime_proxy_info", None)
                        if info and info.url and info.token:
                            proxies[s.id] = (info.url, info.token)
                    self._proxies = proxies
                at = now()
                account = Account(
                    id=vault.id,
                    email=email,
                    status="connected",
                    balance_cu=usage.paid_compute_units_balance,
                    rate=Rate(
                        source="provider_reported",
                        cu_per_hour=usage.consumption_rate_hourly,
                        observed_at=at,
                    ),
                    assignment_count=usage.assignments_count,
                    sampled_at=at,
                )
                if creds.to_json() != raw:
                    with self.db.transaction(True) as s:
                        s.save(self.seal(vault.id, creds, email))
            except (
                InvalidToken,
                ValueError,
                ValidationError,
                client.ColabRequestError,
                requests.RequestException,
                RefreshError,
                TransportError,
                AttributeError,
            ) as exc:
                problem = translate(exc)
                if problem.code == "auth_expired":
                    self.alert(vault.id, "account.auth_expired", True)
                if problem.status == 429:
                    delay = retry_seconds(problem.retry_after)
                    with self.db.transaction(True) as store:
                        store.defer(vault.id, delay if delay is not None else 60)
                raise problem from None
            self.alert(vault.id, "account.auth_expired", False)
            with self.db.transaction() as store:
                reserve = store.settings().reserve_cu
            self.alert(vault.id, "account.low_balance", account.balance_cu <= reserve)
            self.cache = (monotonic() + 15, (account, sessions))
            return account, sessions


def router(access):
    api = APIRouter(prefix="/api/v1")

    @api.post("/auth/google/start")
    def start(request: Request):
        return access.start(request)

    @api.post("/auth/google/complete")
    def complete(request: Request, data: Exchange):
        return access.complete(request, data)

    @api.post("/accounts/{id}/logout")
    def logout(request: Request, id: str):
        return access.logout(request, id)

    @api.post("/scheduler/preflight")
    def preflight(data: Schedule):
        return access.runtime.preflight(data)

    @api.get("/accounts")
    def accounts(page: Pagination):
        account, _ = access.read()
        return page([account] if account else [])

    @api.get("/accounts/{id}")
    def account(id: str):
        account, _ = access.read()
        if not account or account.id != id:
            raise Problem("not_found", 404)
        return account

    @api.get("/gpus")
    def gpus(page: Pagination, account_id: str | None = None):
        if account_id:
            account(account_id)
        return page(
            [
                Hardware(
                    gpu=g,
                    selectable=access.allow_allocate,
                    vram_options_mib=[],
                    rate=unavailable(),
                )
                for g in Gpu
            ]
        )

    def merged_sessions():
        _, remote = access.read()
        with access.db.transaction() as store:
            local = {s.id: s for s in store.all(Session)}
        by_id = {s.id: s for s in remote}
        merged = []
        for sid, item in local.items():
            if item.status != "released" or sid not in by_id:
                merged.append(item)
            else:
                merged.append(by_id[sid])
        for sid, item in by_id.items():
            if sid not in local:
                merged.append(item)
        return merged

    @api.get("/sessions")
    def sessions(page: Pagination, status: SessionState | None = None):
        items = merged_sessions()
        result = page([s for s in items if not status or s.status == status])
        result["items"] = [enrich(s) for s in result["items"]]
        return result

    @api.get("/sessions/{id}")
    def session(id: str):
        for item in merged_sessions():
            if item.id == id:
                return enrich(item)
        raise Problem("not_found", 404)

    @api.get("/sessions/{id}/metrics")
    def metrics(id: str):
        return session(id).metrics

    if access.allow_allocate:

        @api.post("/scheduler/tasks")
        def schedule(request: Request, data: Schedule):
            return access.runtime.schedule(request, data)

        @api.post("/scheduler/tasks/{id}/pause")
        @api.post("/scheduler/tasks/{id}/resume")
        @api.post("/scheduler/tasks/{id}/cancel")
        def control(request: Request, id: str):
            action = request.url.path.split("/")[-1]
            return access.runtime.control(request, id, action)

        @api.post("/sessions/{id}/claim")
        @api.post("/sessions/{id}/stop")
        def manage(request: Request, id: str):
            action = request.url.path.split("/")[-1]
            return access.runtime.manage(request, id, action)

        @api.post("/sessions/{id}/extend")
        def extend(request: Request, id: str, data: Extend):
            return access.runtime.manage(request, id, "extend", data)

    mount_readonly(
        api,
        access.db,
        session_exists=lambda sid: any(item.id == sid for item in merged_sessions()),
    )
    templates.mount(
        api,
        access.db,
        Pagination,
        allow_deploy=access.allow_allocate,
        deploy_handlers=(
            access.runtime.start_deployment,
            access.runtime.cancel_deployment,
            access.runtime.redeploy,
        )
        if access.allow_allocate
        else None,
    )
    return api
