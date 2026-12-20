"""Use per-GPU quotes only. Never infer a new runtime's price from account usage."""

from decimal import Decimal

from models import CandidateCheck, Preflight, Rate
from storage import now


def affordable_seconds(budget, hourly):
    if budget is None or hourly is None or hourly <= 0:
        return None
    return int(Decimal(str(max(0, budget))) * 3600 / Decimal(str(hourly)))


def available_budget(balance, settings):
    if balance is None:
        return None
    available = Decimal(str(balance)) - Decimal(str(settings.reserve_cu))
    return max(0, min(settings.max_session_cu, float(available)))


def evaluate(
    provider,
    account,
    inventory_count,
    settings,
    policy,
    quotes,
    busy=False,
    allow_allocate=False,
):
    blocked = []
    if provider != "mock" and not (provider == "colab" and allow_allocate):
        blocked.append("unsupported")
    if account.status != "connected":
        blocked.append("auth_expired")
    if (
        account.assignment_count is None
        or inventory_count is None
        or account.assignment_count != inventory_count
    ):
        blocked.append("allocation_uncertain")
    if busy or account.assignment_count or inventory_count:
        blocked.append("conflict")
    budget = available_budget(account.balance_cu, settings)
    if budget is None:
        blocked.append("provider_unavailable")
    elif budget <= 0:
        blocked.append("low_balance")
    candidates = []
    for target in policy.priority:
        errors = []
        rate = quotes.get(
            target.gpu, Rate(source="unavailable", cu_per_hour=None, observed_at=None)
        )
        price = rate.cu_per_hour if rate.source != "unavailable" else None
        if not price:
            if not (
                provider == "colab"
                and allow_allocate
                and policy.max_cu_per_hour is None
            ):
                errors.append("rate_unknown")
        elif policy.max_cu_per_hour is not None and price > policy.max_cu_per_hour:
            errors.append("rate_exceeded")
        seconds = affordable_seconds(budget, price)
        if seconds == 0 and budget:
            errors.append("low_balance")
        duration = (
            min(seconds, settings.run_minutes * 60) if seconds is not None else None
        )
        candidates.append(
            CandidateCheck(
                gpu=target.gpu,
                min_vram_mib=max(target.min_vram_mib, policy.min_vram_mib),
                rate=rate,
                affordable_seconds=seconds,
                projected_cu=duration * price / 3600 if duration is not None else None,
                blockers=errors,
            )
        )
    if all(c.blockers for c in candidates):
        blocked.extend(code for c in candidates for code in c.blockers)
    return Preflight(
        provider=provider,
        account_id=account.id,
        checked_at=now(),
        allowed=not blocked,
        balance_cu=account.balance_cu,
        reserve_cu=settings.reserve_cu,
        budget_cu=budget,
        run_minutes=settings.run_minutes,
        claim_minutes=settings.claim_minutes,
        blockers=list(dict.fromkeys(blocked)),
        candidates=candidates,
    )
