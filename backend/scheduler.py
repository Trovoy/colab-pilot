import asyncio
from dataclasses import dataclass
from math import log
from random import random
from typing import Protocol

from models import ErrorCode, Gpu, Policy, TaskState


@dataclass(frozen=True)
class Allocation:
    endpoint: str
    gpu: Gpu
    vram_mib: int | None


class Provider(Protocol):
    async def allocate(self, gpu: Gpu) -> Allocation: ...
    async def inventory(self) -> list[Allocation]: ...


class Rejected(Exception):
    def __init__(self, code: ErrorCode, retry_after: int | None = None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


@dataclass(frozen=True)
class Result:
    state: TaskState
    error: ErrorCode | None = None
    delay: float | None = None
    allocation: Allocation | None = None
    observed: tuple[Allocation, ...] | None = None
    retry_after: int | None = None


def retry_delay(
    policy: Policy, index: int, server_delay: int | None, draw: float
) -> float:
    retry = policy.retry
    base = min(retry.initial_seconds, retry.cap_seconds)
    if retry.multiplier > 1:
        threshold = log(retry.cap_seconds / base) / log(retry.multiplier)
        base = (
            retry.cap_seconds if index >= threshold else base * retry.multiplier**index
        )
    jittered = base * (1 + retry.jitter_fraction * draw)
    return max(server_delay or 0, min(retry.cap_seconds, jittered))


async def attempt(
    provider: Provider, policy: Policy, index: int, remaining: float
) -> Result:
    """Perform one reserved attempt after admission checks. Never infer ownership from inventory."""
    if remaining <= 0:
        return Result(TaskState.TIMED_OUT, ErrorCode.TIMEOUT)
    target = policy.priority[index % len(policy.priority)]
    try:
        async with asyncio.timeout(remaining):
            allocation = await provider.allocate(target.gpu)
    except (OSError, TimeoutError):
        try:
            async with asyncio.timeout(15):
                observed = tuple(await provider.inventory())
        except (OSError, Rejected):
            observed = None
        return Result(
            TaskState.RECONCILING, ErrorCode.ALLOCATION_UNCERTAIN, observed=observed
        )
    except Rejected as exc:
        if exc.code == ErrorCode.RATE_LIMITED and exc.retry_after is None:
            return Result(TaskState.PAUSED, exc.code)
        if exc.code not in (ErrorCode.CAPACITY_EXHAUSTED, ErrorCode.RATE_LIMITED):
            return Result(TaskState.FAILED, exc.code)
        delay = retry_delay(policy, index, exc.retry_after, random())
        return Result(
            TaskState.WAITING,
            exc.code,
            delay=min(delay, remaining),
            retry_after=exc.retry_after,
        )
    floor = max(policy.min_vram_mib, target.min_vram_mib)
    if allocation.gpu == target.gpu and floor and allocation.vram_mib is None:
        return Result(
            TaskState.RECONCILING, ErrorCode.ALLOCATION_UNCERTAIN, allocation=allocation
        )
    if allocation.gpu != target.gpu or (
        allocation.vram_mib is not None and allocation.vram_mib < floor
    ):
        return Result(
            TaskState.RECONCILING, ErrorCode.HARDWARE_MISMATCH, allocation=allocation
        )
    return Result(TaskState.SUCCEEDED, allocation=allocation)


def may_release(account_id: str, endpoint: str, owned: set[tuple[str, str]]) -> bool:
    return bool(account_id and endpoint and (account_id, endpoint) in owned)
