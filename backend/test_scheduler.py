import asyncio
from unittest.mock import AsyncMock

from models import ErrorCode, Gpu, Policy, TaskState
from scheduler import Allocation, Provider, Rejected, attempt, may_release, retry_delay


def run(outcome, index=0, remaining=7200):
    provider = AsyncMock(spec=Provider)
    if isinstance(outcome, Exception):
        provider.allocate.side_effect = outcome
    else:
        provider.allocate.return_value = outcome
    provider.inventory.return_value = [Allocation("foreign", Gpu.G4, 95000)]
    result = asyncio.run(attempt(provider, Policy(), index, remaining))
    assert provider.allocate.await_count == int(remaining > 0)
    return result


def test_ambiguous():
    result = run(TimeoutError())
    assert result.state == TaskState.RECONCILING and result.allocation is None
    assert result.observed[0].endpoint == "foreign"
    assert not may_release("me", "foreign", {("other", "foreign"), ("me", "local")})


def test_hardware():
    unknown = run(Allocation("own", Gpu.A100, None), 2)
    assert unknown.state == TaskState.RECONCILING
    assert unknown.error == ErrorCode.ALLOCATION_UNCERTAIN
    assert unknown.allocation.endpoint == "own"
    assert (
        run(Allocation("own", Gpu.A100, 40000), 2).error == ErrorCode.HARDWARE_MISMATCH
    )
    assert run(Allocation("own", Gpu.A100, 81000), 2).state == TaskState.SUCCEEDED


def test_limits():
    assert run(None, remaining=0).state == TaskState.TIMED_OUT
    assert run(Rejected(ErrorCode.RATE_LIMITED, 600)).delay == 600
    assert run(Rejected(ErrorCode.RATE_LIMITED)).state == TaskState.PAUSED
    assert run(Rejected(ErrorCode.PERMISSION_DENIED)).state == TaskState.FAILED
    assert run(Rejected(ErrorCode.CAPACITY_EXHAUSTED)).state == TaskState.WAITING
    assert retry_delay(Policy(), 10000, None, 1) == 180
