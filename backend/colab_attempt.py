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

from models import ErrorCode, Gpu
from scheduler import Allocation, Rejected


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
    status = exc.response.status_code
    if status == 429:
        return Rejected(
            ErrorCode.RATE_LIMITED,
            retry_seconds(exc.response.headers.get("Retry-After")),
        )
    if status == 401:
        return Rejected(ErrorCode.AUTH_EXPIRED)
    if status == 403:
        return Rejected(ErrorCode.PERMISSION_DENIED)
    if status == 412:
        return Rejected(ErrorCode.QUOTA_EXCEEDED)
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

    async def allocate(self, gpu):
        if self.used:
            raise OSError()
        self.used = True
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
            raise classify(exc, submitted) from None
        except (requests.RequestException, ValueError, AttributeError, TypeError):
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
