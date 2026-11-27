"""Global automation switches an admin controls: the emergency pause and the AI spend caps (SPEC §6.L)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AiUsageLog, Setting, User
from app.errors import AppError
from app.services import audit
from app.services import automation_logic as al

KEY = "automation"
DEFAULT: dict[str, Any] = {
    "paused": False,
    "pause_reason": None,
    "paused_at": None,
    "max_spend_day": None,
    "max_spend_month": None,
    "max_active_runs": 2,
}


async def get(session: AsyncSession) -> dict[str, Any]:
    row = (
        await session.execute(select(Setting).where(Setting.scope == "global", Setting.key == KEY))
    ).scalar_one_or_none()
    return {**DEFAULT, **(row.value if row else {})}


async def _save(session: AsyncSession, value: dict[str, Any]) -> None:
    row = (
        await session.execute(select(Setting).where(Setting.scope == "global", Setting.key == KEY).with_for_update())
    ).scalar_one_or_none()
    if row is None:
        session.add(Setting(scope="global", key=KEY, value=value))
    else:
        row.value = value


async def update_caps(session: AsyncSession, actor: User, body: dict[str, Any], ip: str | None) -> dict[str, Any]:
    cur = await get(session)
    new = dict(cur)
    try:
        for k in ("max_spend_day", "max_spend_month"):
            if k in body:
                m = al.money(body[k])
                new[k] = None if m is None else str(m)
    except al.RuleError as exc:
        raise AppError("invalid_cap", str(exc), 400) from exc
    if "max_active_runs" in body:
        try:
            n = int(body["max_active_runs"])
        except (TypeError, ValueError):
            raise AppError("invalid_limit", "max_active_runs must be a whole number.", 400) from None
        if not 1 <= n <= 10:
            raise AppError("invalid_limit", "max_active_runs must be 1 to 10.", 400)
        new["max_active_runs"] = n
    await _save(session, new)
    audit.record(
        session,
        "settings.automation_updated",
        actor_id=actor.id,
        details={k: new[k] for k in ("max_spend_day", "max_spend_month", "max_active_runs")},
        ip=ip,
    )
    await session.commit()
    return await get(session)


async def set_paused(
    session: AsyncSession, actor: User, paused: bool, reason: str | None, ip: str | None
) -> dict[str, Any]:
    new = {**(await get(session))}
    new["paused"] = paused
    new["pause_reason"] = (reason or "").strip()[:300] or None if paused else None
    new["paused_at"] = datetime.now(UTC).isoformat() if paused else None
    await _save(session, new)
    audit.record(
        session,
        "automation.paused" if paused else "automation.resumed",
        actor_id=actor.id,
        details={"reason": new["pause_reason"]},
        ip=ip,
    )
    await session.commit()
    return await get(session)


async def spend(session: AsyncSession, now: datetime, *, unpriced_since_month: bool) -> tuple[Decimal, Decimal, int]:
    """(spent today, spent this month, calls that used tokens but have no known price), all UTC."""
    day, month = al.day_start(now), al.month_start(now)

    async def total(since: datetime) -> Decimal:
        q = select(func.coalesce(func.sum(AiUsageLog.cost_est), 0)).where(AiUsageLog.created_at >= since)
        return Decimal(str((await session.execute(q)).scalar_one()))

    since = month if unpriced_since_month else day
    unpriced = (
        await session.execute(
            select(func.count())
            .select_from(AiUsageLog)
            .where(AiUsageLog.created_at >= since, AiUsageLog.cost_est.is_(None), AiUsageLog.status == "ok")
        )
    ).scalar_one()
    return await total(day), await total(month), int(unpriced)
