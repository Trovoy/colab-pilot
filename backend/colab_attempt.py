"""Single-attempt CLI protocol adapter. The application supplies an offline transport only."""

import asyncio
import json
import logging
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from math import ceil
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import requests
from colab_cli import client
from pydantic import ValidationError

from models import ErrorCode, Gpu
from scheduler import Allocation, Rejected

LOGGER = logging.getLogger(__name__)
_OUTCOME_LABELS = {
    0: "UNDEFINED_OUTCOME",
    "0": "UNDEFINED_OUTCOME",
    "UNDEFINED_OUTCOME": "UNDEFINED_OUTCOME",
    1: "QUOTA_DENIED_REQUESTED_VARIANTS",
    "1": "QUOTA_DENIED_REQUESTED_VARIANTS",
    "QUOTA_DENIED_REQUESTED_VARIANTS": "QUOTA_DENIED_REQUESTED_VARIANTS",
    2: "QUOTA_EXCEEDED_USAGE_TIME",
    "2": "QUOTA_EXCEEDED_USAGE_TIME",
    "QUOTA_EXCEEDED_USAGE_TIME": "QUOTA_EXCEEDED_USAGE_TIME",
    4: "SUCCESS",
    "4": "SUCCESS",
    "SUCCESS": "SUCCESS",
    5: "DENYLISTED",
    "5": "DENYLISTED",
    "DENYLISTED": "DENYLISTED",
}
_OUTCOME_ERRORS = {
    "QUOTA_DENIED_REQUESTED_VARIANTS": ErrorCode.CAPACITY_EXHAUSTED,
    "QUOTA_EXCEEDED_USAGE_TIME": ErrorCode.QUOTA_EXCEEDED,
    "DENYLISTED": ErrorCode.PERMISSION_DENIED,
}


def _parse_json_object(body):
    if not isinstance(body, str):
        return None
    text = body.lstrip()
    if text.startswith(")]}'"):
        _, _, text = text.partition("\n")
    if not text.strip():
        return None
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _normalize_outcome(value):
    if value is None:
        return None
    if type(value) is int:
        return _OUTCOME_LABELS.get(value, "UNKNOWN")
    if isinstance(value, str):
        return _OUTCOME_LABELS.get(value.strip().upper(), "UNKNOWN")
    return "UNKNOWN"


def classify_outcome(payload):
    if not isinstance(payload, dict) or "endpoint" in payload:
        return None
    label = _normalize_outcome(payload.get("outcome"))
    code = _OUTCOME_ERRORS.get(label)
    return Rejected(code) if code is not None else None


def _validation_payload(exc):
    for err in exc.errors():
        if (
            err.get("type") == "missing"
            and err.get("loc") == ("endpoint",)
            and isinstance(err.get("input"), dict)
        ):
            return err["input"]
    return None


def retry_seconds(value, at=None):
    if not value:
        return None
    try:
        if value.isascii() and value.isdecimal():
            return int(value)
        date = parsedate_to_datetime(value)
        if not date.tzinfo:
            return None
        return max(0, ceil((date - (at or datetime.now(UTC))).total_seconds()))
    except (ValueError, OverflowError, TypeError):
        return None


def classify(exc, submitted):
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status == 429:
        headers = getattr(response, "headers", None) or {}
        return Rejected(
            ErrorCode.RATE_LIMITED,
            retry_seconds(headers.get("Retry-After")),
        )
    if status == 401:
        return Rejected(ErrorCode.AUTH_EXPIRED)
    if status == 403:
        return Rejected(ErrorCode.PERMISSION_DENIED)
    if status == 412:
        return Rejected(ErrorCode.QUOTA_EXCEEDED)
    if status in (400, 409, 503):
        rejected = classify_outcome(
            _parse_json_object(getattr(exc, "response_body", None))
        )
        if rejected is not None:
            return rejected
    # A gateway failure is not proof of GPU scarcity or of a failed POST.
    if submitted:
        return OSError()
    return Rejected(ErrorCode.PROVIDER_UNAVAILABLE)


class SingleAttempt:
    def __init__(self, api, identifier, vram):
        self.api = api
        self.identifier = UUID(identifier)
        self.vram = vram
        self.used = False
        self.proxy = None
        self.reconcile_error = ErrorCode.NETWORK_ERROR

    async def allocate(self, gpu):
        if self.used:
            raise OSError()
        self.used = True
        self.reconcile_error = ErrorCode.NETWORK_ERROR
        args = dict(
            notebook_hash=self.identifier,
            variant=client.Variant.GPU,
            accelerator=client.Accelerator(gpu.value),
        )
        submitted = False
        try:
            challenge = await asyncio.to_thread(self.api._get_assignment, **args)
            if isinstance(challenge, client.Assignment):
                raise OSError()
            if (
                not challenge.token
                or challenge.nbh != client.uuid_to_web_safe_base64(self.identifier)
                or challenge.acc.upper() != gpu.value
                or challenge.variant != client.Variant.GPU
            ):
                raise Rejected(ErrorCode.PROVIDER_UNAVAILABLE)
            submitted = True
            result = await asyncio.to_thread(
                self.api._post_assignment, xsrf_token=challenge.token, **args
            )
            if not result.endpoint or result.variant != client.AssignmentVariant.GPU:
                raise OSError()
            actual = Gpu(result.accelerator.value)
            self.proxy = getattr(result, "runtime_proxy_info", None)
            return Allocation(result.endpoint, actual, self.vram.get(actual))
        except client.ColabRequestError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            mapped = classify(exc, submitted)
            if not isinstance(mapped, Rejected) and status in (502, 503, 504):
                self.reconcile_error = ErrorCode.PROVIDER_UNAVAILABLE
            payload = _parse_json_object(getattr(exc, "response_body", None))
            LOGGER.warning(
                "colab assign %s failed (%s): exc=%s status=%s outcome=%s -> %s",
                gpu.value,
                "post" if submitted else "get",
                type(exc).__name__,
                status,
                _normalize_outcome(payload.get("outcome")) if payload else None,
                mapped.code.value if isinstance(mapped, Rejected) else "reconciling",
            )
            raise mapped from None
        except ValidationError as exc:
            payload = _validation_payload(exc)
            mapped = classify_outcome(payload) if submitted else None
            action = (
                mapped.code.value
                if mapped is not None
                else ("reconciling" if submitted else ErrorCode.NETWORK_ERROR.value)
            )
            LOGGER.warning(
                "colab assign %s failed (%s): exc=%s status=%s outcome=%s -> %s",
                gpu.value,
                "post" if submitted else "get",
                type(exc).__name__,
                200,
                _normalize_outcome(payload.get("outcome")) if payload else None,
                action,
            )
            if mapped is not None:
                raise mapped from None
            if submitted:
                raise OSError() from None
            raise Rejected(ErrorCode.NETWORK_ERROR) from None
        except (
            requests.RequestException,
            ValueError,
            AttributeError,
            TypeError,
        ) as exc:
            LOGGER.warning(
                "colab assign %s failed (%s): exc=%s status=%s outcome=%s -> %s",
                gpu.value,
                "post" if submitted else "get",
                type(exc).__name__,
                None,
                None,
                "reconciling" if submitted else ErrorCode.NETWORK_ERROR.value,
            )
            if submitted:
                raise OSError() from None
            raise Rejected(ErrorCode.NETWORK_ERROR) from None

    async def inventory(self):
        try:
            entries = await asyncio.to_thread(self.api.list_assignments)
            return [
                Allocation(a.endpoint, Gpu(a.accelerator.value), None) for a in entries
            ]
        except (
            requests.RequestException,
            client.ColabRequestError,
            ValueError,
            AttributeError,
            TypeError,
        ):
            raise OSError() from None


class OfflineTransport:
    """Return synthetic CLI wire responses without a network session."""

    def __init__(self):
        self.entries = []

    def request(self, method, url, **kwargs):
        parsed = urlsplit(url)
        if parsed.path == "/tun/m/assignments" and method == "GET":
            data = {"assignments": self.entries}
        elif parsed.path == "/tun/m/assign":
            params = parse_qs(parsed.query)
            gpu = params["accelerator"][0]
            if method == "GET":
                data = {
                    "nbh": params["nbh"][0],
                    "token": "mock",
                    "acc": gpu,
                    "variant": "GPU",
                }
            elif method == "POST" and not self.entries:
                data = {
                    "endpoint": uuid4().hex,
                    "accelerator": gpu,
                    "variant": 1,
                    "runtimeProxyInfo": {
                        "url": "https://example.invalid",
                        "token": "mock",
                        "tokenExpiresInSeconds": 60,
                    },
                }
                self.entries.append({**data, "machineShape": 0})
            else:
                raise OSError()
        else:
            raise OSError()
        response = requests.Response()
        response.status_code = 200
        response.request = requests.Request(method, url).prepare()
        response._content = json.dumps(data).encode()
        return response


def simulation(identifier, vram):
    silent = logging.Logger("pilot.offline")
    silent.disabled = True
    api = client.Client(client.Prod(), OfflineTransport(), logger=silent)
    return SingleAttempt(api, identifier, vram)
