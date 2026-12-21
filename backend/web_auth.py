"""Operator HttpOnly session cookies and WebAuthn Passkey authentication."""

import base64
import hashlib
import hmac
import json
import threading
from collections import deque
from datetime import timedelta
from secrets import compare_digest
from time import monotonic
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Request, Response
from pydantic import AwareDatetime, BaseModel, Field
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidRegistrationResponse,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from models import Ack, Model
from storage import Problem, now

COOKIE_NAME = "pilot_session"
SESSION_TTL = 7 * 86400
CHALLENGE_TTL = 300

PUBLIC_AUTH_PATHS = frozenset(
    {
        "/api/v1/auth/session",
        "/api/v1/auth/session/login",
        "/api/v1/auth/session/logout",
        "/api/v1/auth/passkey/login/options",
        "/api/v1/auth/passkey/login/verify",
    }
)


class WebSession(BaseModel):
    id: str
    expires_at: AwareDatetime
    method: Literal["token", "passkey"] = "token"


class PasskeyRecord(BaseModel):
    id: str
    public_key_b64: str
    sign_count: int = 0
    label: str = "Passkey"
    created_at: AwareDatetime
    last_used_at: AwareDatetime | None = None


class PasskeySummary(Model):
    id: str
    label: str
    created_at: AwareDatetime
    last_used_at: AwareDatetime | None = None


class AuthSessionStatus(Model):
    authenticated: bool
    method: Literal["bearer", "cookie", "none"]
    passkey_registered: bool
    passkey_supported: bool
    rp_id: str | None = None


class TokenLogin(Model):
    token: str = Field(min_length=1, max_length=256)


class PasskeyRegisterVerify(Model):
    credential: dict[str, Any]
    label: str = Field(default="1Password Passkey", min_length=1, max_length=64)


class PasskeyLoginVerify(Model):
    credential: dict[str, Any]


class PasskeyList(Model):
    total: int
    items: list[PasskeySummary]


class PasskeyOptions(BaseModel, extra="allow"):
    challenge: str


class WebAuth:
    def __init__(self, db, secret: str, origin: str | None):
        self.db = db
        self.secret = secret
        self.origin = (origin or "").rstrip("/") or None
        parsed = urlsplit(self.origin) if self.origin else None
        self.rp_id = parsed.hostname if parsed and parsed.hostname else None
        self.secure_cookie = bool(self.origin and self.origin.startswith("https://"))
        self._lock = threading.RLock()
        self._reg_challenge = {}
        self._auth_challenge = {}
        self._attempts = deque()
        self._mem_sessions: dict[str, WebSession] = {}

    def limit_login(self):
        with self._lock:
            at = monotonic()
            while self._attempts and self._attempts[0] <= at - 60:
                self._attempts.popleft()
            if len(self._attempts) >= 30:
                error = Problem("rate_limited", 429)
                error.retry_after = "60"
                raise error
            self._attempts.append(at)

    def _remember(self, cache, challenge):
        with self._lock:
            at = now()
            for key in list(cache):
                if cache[key] <= at:
                    del cache[key]
            if len(cache) >= 64:
                error = Problem("rate_limited", 429)
                error.retry_after = "60"
                raise error
            cache[challenge] = at + timedelta(seconds=CHALLENGE_TTL)

    def _consume(self, cache, credential):
        try:
            raw = credential["response"]["clientDataJSON"]
            if not isinstance(raw, str) or len(raw) > 16384:
                return None
            challenge = json.loads(base64url_to_bytes(raw))["challenge"]
            if not isinstance(challenge, str):
                return None
            key = base64url_to_bytes(challenge)
        except (KeyError, TypeError, ValueError, RecursionError):
            return None
        with self._lock:
            expiry = cache.pop(key, None)
            return key if expiry and expiry > now() else None

    def _sign(self, sid: str, exp: int) -> str:
        payload = f"{sid}.{exp}".encode("ascii")
        sig = hmac.new(self.secret.encode("ascii"), payload, hashlib.sha256).digest()
        return (
            f"{sid}.{exp}.{base64.urlsafe_b64encode(sig).decode('ascii').rstrip('=')}"
        )

    def _parse_cookie(self, raw: str | None) -> str | None:
        if not raw:
            return None
        parts = raw.split(".")
        if len(parts) != 3:
            return None
        sid, exp_s, _ = parts
        if (
            not raw.isascii()
            or len(sid) != 32
            or len(exp_s) > 12
            or not exp_s.isdecimal()
        ):
            return None
        exp = int(exp_s)
        if exp <= int(now().timestamp()):
            return None
        expected = self._sign(sid, exp)
        if not compare_digest(raw.encode("ascii", "ignore"), expected.encode("ascii")):
            return None
        return sid

    def verify_cookie(self, raw: str | None) -> bool:
        sid = self._parse_cookie(raw)
        if not sid:
            return False
        if self.db:
            with self.db.transaction() as store:
                sess = store.get(WebSession, sid, False)
                return bool(sess and sess.expires_at > now())
        with self._lock:
            sess = self._mem_sessions.get(sid)
            return bool(sess and sess.expires_at > now())

    def issue_cookie(
        self, response: Response, method: Literal["token", "passkey"]
    ) -> None:
        sid = uuid4().hex
        expires_at = now() + timedelta(seconds=SESSION_TTL)
        sess = WebSession(id=sid, expires_at=expires_at, method=method)
        if self.db:
            with self.db.transaction(True) as store:
                store.sql(
                    "DELETE FROM records WHERE kind='WebSession' AND julianday(json_extract(payload,'$.expires_at'))<=julianday('now')"
                )
                store.save(sess)
        else:
            with self._lock:
                self._mem_sessions = {
                    k: v for k, v in self._mem_sessions.items() if v.expires_at > now()
                }
                self._mem_sessions[sid] = sess
        value = self._sign(sid, int(expires_at.timestamp()))
        response.set_cookie(
            key=COOKIE_NAME,
            value=value,
            max_age=SESSION_TTL,
            path="/api/v1",
            httponly=True,
            secure=self.secure_cookie,
            samesite="strict",
        )

    def revoke_cookie(self, raw: str | None, response: Response) -> None:
        sid = self._parse_cookie(raw)
        if sid:
            if self.db:
                with self.db.transaction(True) as store:
                    store.sql(
                        "DELETE FROM records WHERE kind='WebSession' AND id=:id",
                        id=sid,
                    )
            else:
                with self._lock:
                    self._mem_sessions.pop(sid, None)
        response.delete_cookie(
            key=COOKIE_NAME,
            path="/api/v1",
            httponly=True,
            secure=self.secure_cookie,
            samesite="strict",
        )

    def passkeys(self) -> list[PasskeyRecord]:
        if not self.db:
            return []
        with self.db.transaction() as store:
            return store.all(PasskeyRecord)

    def _require_rp(self):
        if not self.db or not self.rp_id or not self.origin:
            raise Problem("unsupported", 501)

    def register_options(self) -> dict[str, Any]:
        self._require_rp()
        existing = [
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(p.id))
            for p in self.passkeys()
        ]
        opts = generate_registration_options(
            rp_id=self.rp_id,
            rp_name="Colab Pilot",
            user_id=b"pilot-operator",
            user_name="operator",
            user_display_name="Colab Pilot Operator",
            exclude_credentials=existing,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
        )
        self._remember(self._reg_challenge, opts.challenge)
        return json.loads(options_to_json(opts))

    def register_verify(self, data: PasskeyRegisterVerify) -> PasskeySummary:
        self._require_rp()
        pending = self._consume(self._reg_challenge, data.credential)
        if not pending:
            raise Problem("invalid_request", 400)
        try:
            verified = verify_registration_response(
                credential=data.credential,
                expected_challenge=pending,
                expected_origin=self.origin,
                expected_rp_id=self.rp_id,
                require_user_verification=True,
            )
        except (InvalidRegistrationResponse, ValueError, KeyError, TypeError):
            raise Problem("invalid_request", 400) from None
        record = PasskeyRecord(
            id=bytes_to_base64url(verified.credential_id),
            public_key_b64=bytes_to_base64url(verified.credential_public_key),
            sign_count=verified.sign_count,
            label=data.label.strip() or "Passkey",
            created_at=now(),
        )
        with self.db.transaction(True) as store:
            store.save(record)
        return PasskeySummary(
            id=record.id,
            label=record.label,
            created_at=record.created_at,
            last_used_at=record.last_used_at,
        )

    def login_options(self) -> dict[str, Any]:
        self._require_rp()
        keys = self.passkeys()
        if not keys:
            raise Problem("not_found", 404)
        allow = [
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(p.id)) for p in keys
        ]
        opts = generate_authentication_options(
            rp_id=self.rp_id,
            allow_credentials=allow,
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        self._remember(self._auth_challenge, opts.challenge)
        return json.loads(options_to_json(opts))

    def login_verify(
        self, data: PasskeyLoginVerify, response: Response
    ) -> AuthSessionStatus:
        self._require_rp()
        pending = self._consume(self._auth_challenge, data.credential)
        if not pending:
            raise Problem("unauthorized", 401)
        cred_id = data.credential.get("id") or data.credential.get("rawId")
        if not isinstance(cred_id, str):
            raise Problem("unauthorized", 401)
        with self.db.transaction() as store:
            record = store.get(PasskeyRecord, cred_id, False)
        if not record:
            raise Problem("unauthorized", 401)
        try:
            verified = verify_authentication_response(
                credential=data.credential,
                expected_challenge=pending,
                expected_origin=self.origin,
                expected_rp_id=self.rp_id,
                credential_public_key=base64url_to_bytes(record.public_key_b64),
                credential_current_sign_count=record.sign_count,
                require_user_verification=True,
            )
        except (InvalidAuthenticationResponse, ValueError, KeyError, TypeError):
            raise Problem("unauthorized", 401) from None
        record.sign_count = verified.new_sign_count
        record.last_used_at = now()
        with self.db.transaction(True) as store:
            current = store.get(PasskeyRecord, cred_id, False)
            if (
                not current
                or current.public_key_b64 != record.public_key_b64
                or (current.sign_count and current.sign_count >= record.sign_count)
            ):
                raise Problem("unauthorized", 401)
            store.save(record)
        self.issue_cookie(response, "passkey")
        return AuthSessionStatus(
            authenticated=True,
            method="cookie",
            passkey_registered=True,
            passkey_supported=True,
            rp_id=self.rp_id,
        )

    def delete_passkey(self, cred_id: str) -> Ack:
        self._require_rp()
        with self.db.transaction(True) as store:
            store.get(PasskeyRecord, cred_id)
            store.sql(
                "DELETE FROM records WHERE kind='PasskeyRecord' AND id=:id",
                id=cred_id,
            )
        return Ack(id=cred_id, ok=True)


def router(auth: WebAuth) -> APIRouter:
    api = APIRouter(prefix="/api/v1")

    @api.get("/auth/session")
    def session_status(request: Request) -> AuthSessionStatus:
        bearer = compare_digest(
            request.headers.get("authorization", "").encode(),
            f"Bearer {auth.secret}".encode(),
        )
        cookie_ok = auth.verify_cookie(request.cookies.get(COOKIE_NAME))
        method: Literal["bearer", "cookie", "none"] = (
            "bearer" if bearer else "cookie" if cookie_ok else "none"
        )
        keys = auth.passkeys()
        return AuthSessionStatus(
            authenticated=bearer or cookie_ok,
            method=method,
            passkey_registered=bool(keys),
            passkey_supported=bool(auth.db and auth.rp_id and auth.origin),
            rp_id=auth.rp_id,
        )

    @api.post("/auth/session/login")
    def token_login(data: TokenLogin, response: Response) -> AuthSessionStatus:
        auth.limit_login()
        if not compare_digest(data.token.encode(), auth.secret.encode()):
            raise Problem("unauthorized", 401)
        auth.issue_cookie(response, "token")
        return AuthSessionStatus(
            authenticated=True,
            method="cookie",
            passkey_registered=bool(auth.passkeys()),
            passkey_supported=bool(auth.db and auth.rp_id and auth.origin),
            rp_id=auth.rp_id,
        )

    @api.post("/auth/session/logout")
    def session_logout(request: Request, response: Response) -> Ack:
        auth.revoke_cookie(request.cookies.get(COOKIE_NAME), response)
        return Ack(id="session", ok=True)

    @api.post("/auth/passkey/login/options")
    def passkey_login_options():
        auth.limit_login()
        return auth.login_options()

    @api.post("/auth/passkey/login/verify")
    def passkey_login_verify(data: PasskeyLoginVerify, response: Response):
        auth.limit_login()
        return auth.login_verify(data, response)

    @api.post("/auth/passkey/register/options")
    def passkey_register_options():
        return auth.register_options()

    @api.post("/auth/passkey/register/verify")
    def passkey_register_verify(data: PasskeyRegisterVerify) -> PasskeySummary:
        return auth.register_verify(data)

    @api.get("/auth/passkeys")
    def list_passkeys():
        items = [
            PasskeySummary(
                id=p.id,
                label=p.label,
                created_at=p.created_at,
                last_used_at=p.last_used_at,
            )
            for p in auth.passkeys()
        ]
        return {"total": len(items), "items": items}

    @api.delete("/auth/passkeys/{id}")
    def delete_passkey(id: str) -> Ack:
        return auth.delete_passkey(id)

    return api
