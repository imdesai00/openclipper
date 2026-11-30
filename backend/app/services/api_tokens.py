"""API tokens, their audit trail, and the two-step confirmation (SPEC §6.M, D-082, D-084).

A token acts as the person who made it, and can never do more than that person can: the role checks in every
service still apply. The token adds three limits on top: scopes (read / write / delete), an allow-list of
endpoints, and a rate limit."""

from __future__ import annotations

import logging
import secrets
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import ApiToken, AuditLog, Clip, McpConfirmation, User, VideoSource
from app.errors import AppError, forbidden, not_found, unauthorized
from app.security import api_tokens as at
from app.security import ratelimit
from app.services import audit
from app.services.access import Need, require_project

log = logging.getLogger("openclipper.api_tokens")
CONFIRMATION_TTL = timedelta(minutes=5)
HEADER = "x-confirmation-token"


def _now() -> datetime:
    return datetime.now(UTC)


# ------------------------------------------------------------------------------------------------- tokens
def token_out(t: ApiToken) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "name": t.name,
        "prefix": t.prefix,
        "scopes": list(t.scopes),
        "created_at": t.created_at.isoformat(),
        "expires_at": t.expires_at.isoformat(),
        "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
        "revoked": t.revoked_at is not None,
        "expired": t.expires_at <= _now(),
    }


async def create(
    session: AsyncSession, user: User, name: str, scopes: list[str], days: int | None, ip: str | None
) -> tuple[ApiToken, str]:
    name = name.strip()
    if not 1 <= len(name) <= 100:
        raise AppError("invalid_token", "Give the token a name of 1 to 100 characters.", 400)
    wanted = [s for s in at.SCOPES if s in set(scopes)]
    if not wanted or set(scopes) - set(at.SCOPES):
        raise AppError("invalid_token", f"Choose scopes from: {', '.join(at.SCOPES)}.", 400)
    n = days if days is not None else at.DEFAULT_DAYS
    if not 1 <= n <= at.MAX_DAYS:
        raise AppError("invalid_token", f"A token lasts 1 to {at.MAX_DAYS} days; it cannot be permanent.", 400)
    raw = at.new_token()
    row = ApiToken(
        user_id=user.id,
        name=name,
        token_hash=at.hash_token(raw),
        prefix=at.display_prefix(raw),
        scopes=wanted,
        expires_at=_now() + timedelta(days=n),
    )
    session.add(row)
    await session.flush()
    audit.record(
        session, "token.created", actor_id=user.id, target_type="api_token", target_id=str(row.id),
        details={"name": name, "scopes": wanted, "days": n}, ip=ip,
    )  # fmt: skip
    await session.commit()
    await session.refresh(row)
    return row, raw


async def list_for(session: AsyncSession, user: User) -> list[ApiToken]:
    q = select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.created_at.desc())
    return list((await session.execute(q)).scalars())


async def revoke(session: AsyncSession, user: User, token_id: uuid.UUID, ip: str | None) -> None:
    row = await session.get(ApiToken, token_id)
    if row is None or row.user_id != user.id:
        raise not_found("Token")  # someone else's token looks the same as no token
    if row.revoked_at is None:
        row.revoked_at = _now()
        audit.record(session, "token.revoked", actor_id=user.id, target_type="api_token", target_id=str(row.id), ip=ip)
        await session.commit()


async def authenticate(request: Request, session: AsyncSession, settings: Settings, raw: str) -> User:
    """Check the token, what it may reach, and its rate limit. Marks the request so the call is audited."""
    row = (
        await session.execute(select(ApiToken).where(ApiToken.token_hash == at.hash_token(raw)))
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None or row.expires_at <= _now():
        raise unauthorized("This API token is invalid, revoked or expired.", "invalid_token")
    user = await session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise unauthorized("Account disabled or removed", "account_disabled")

    # From here on the call is the token's, even if it is refused: attempts are audited, not just successes.
    request.state.api_token = {"id": str(row.id), "name": row.name, "scopes": list(row.scopes)}
    path = request.url.path.removeprefix("/api/v1")
    if not at.path_allowed(path):
        raise AppError("not_available_to_tokens", "API tokens cannot use this part of OpenClipper.", 403)
    need = at.scope_for(request.method)
    if need not in row.scopes:
        raise AppError(
            "insufficient_scope",
            f"This token does not have the '{need}' scope. Make a new token with it.",
            403,
            details={"needed": need, "has": list(row.scopes)},
        )
    try:
        ok, retry = await ratelimit.hit(
            request.app.state.redis, f"rl:token:{row.id}", settings.api_token_rate_limit_per_minute, 60
        )
    except Exception:
        log.exception("token rate limiter unavailable")
        ok, retry = True, 0
    if not ok:
        raise AppError("rate_limited", "Too many requests for this token", 429, headers={"Retry-After": str(retry)})
    return user


async def record_call(sm: async_sessionmaker[AsyncSession], request: Request, status: int) -> None:
    """One audit row per call a token makes, reads included (SPEC §6.M). No query string, no body, no token."""
    info = getattr(request.state, "api_token", None)
    if not info:
        return
    try:
        async with sm() as session:
            route = request.scope.get("route")
            tool = request.headers.get("x-mcp-tool", "")[:60] or None
            session.add(
                AuditLog(
                    actor_id=await _owner_id(session, uuid.UUID(info["id"])),
                    actor_kind="mcp",
                    action=f"mcp.{tool}" if tool else "api_token.call",
                    target_type="api",
                    target_id=request.url.path[:100],
                    details={
                        "tool": tool,
                        "method": request.method,
                        "route": getattr(route, "path", None),
                        "status": status,
                        "token_id": info["id"],
                        "token_name": info["name"],
                    },
                    ip=request.client.host if request.client else None,
                    request_id=request.headers.get("x-request-id"),
                )
            )
            await session.execute(
                update(ApiToken).where(ApiToken.id == uuid.UUID(info["id"])).values(last_used_at=func.now())
            )
            await session.commit()
    except Exception:  # an audit failure must be loud, but it must not turn a finished request into an error
        log.exception("could not record the audit row for an API token call")


async def _owner_id(session: AsyncSession, token_id: uuid.UUID) -> uuid.UUID | None:
    return (await session.execute(select(ApiToken.user_id).where(ApiToken.id == token_id))).scalar_one_or_none()


# ------------------------------------------------------------------------------------------------- confirmations
async def _summarise_delete_project(session: AsyncSession, user: User, target: str) -> str:
    project, _ = await require_project(session, user, uuid.UUID(target), Need.OWNER)
    videos = (
        await session.execute(select(func.count()).select_from(VideoSource).where(VideoSource.project_id == project.id))
    ).scalar_one()
    clips = (
        await session.execute(select(func.count()).select_from(Clip).where(Clip.project_id == project.id))
    ).scalar_one()
    return (
        f'Permanently delete the project "{project.name}" with {videos} video{"s" if videos != 1 else ""} and '
        f"{clips} clip{'s' if clips != 1 else ''}, including their files. This cannot be undone."
    )


ACTIONS: dict[str, tuple[str, Callable[[AsyncSession, User, str], Awaitable[str]]]] = {
    "delete_project": ("delete", _summarise_delete_project),
}


async def create_confirmation(
    session: AsyncSession, request: Request, user: User, action: str, target_id: str, ip: str | None
) -> dict[str, Any]:
    """Step one: say exactly what would happen; hand back a code for that one thing, once, valid five minutes."""
    spec = ACTIONS.get(action)
    if spec is None:
        raise AppError("unknown_action", f"Unknown action. Known: {', '.join(ACTIONS)}.", 400)
    scope, summarise = spec
    info = getattr(request.state, "api_token", None)
    if info and scope not in info["scopes"]:
        raise AppError("insufficient_scope", f"This token does not have the '{scope}' scope.", 403)
    try:
        uuid.UUID(target_id)
    except ValueError:
        raise AppError("invalid_target", "That is not a valid id.", 400) from None
    summary = await summarise(session, user, target_id)  # also checks the person may do it, before anything is issued
    raw = secrets.token_urlsafe(24)
    row = McpConfirmation(
        user_id=user.id,
        token_id=uuid.UUID(info["id"]) if info else None,
        action=action,
        target_id=target_id,
        token_hash=at.hash_token(raw),
        summary=summary,
        expires_at=_now() + CONFIRMATION_TTL,
    )
    session.add(row)
    audit.record(
        session, "confirmation.created", actor_id=user.id, target_type=action, target_id=target_id, ip=ip,
        details={"expires_at": row.expires_at.isoformat()},
    )  # fmt: skip
    await session.commit()
    return {
        "action": action,
        "target_id": target_id,
        "summary": summary,
        "confirmation_token": raw,
        "expires_at": row.expires_at.isoformat(),
    }


async def require_confirmation(
    session: AsyncSession, request: Request, user: User, action: str, target_id: str
) -> None:
    """Step two. A signed-in person has their own confirmation in the screen; a token must present a valid code."""
    if not getattr(request.state, "api_token", None):
        return
    raw = request.headers.get(HEADER, "")
    if not raw:
        raise AppError(
            "confirmation_required",
            "This needs two steps: ask for a confirmation first, then repeat the call with the code.",
            403,
        )
    res = await session.execute(
        update(McpConfirmation)
        .where(
            McpConfirmation.token_hash == at.hash_token(raw),
            McpConfirmation.user_id == user.id,
            McpConfirmation.action == action,
            McpConfirmation.target_id == target_id,
            McpConfirmation.used_at.is_(None),
            McpConfirmation.expires_at > _now(),
        )
        .values(used_at=_now())
    )
    if res.rowcount != 1:  # type: ignore[attr-defined]
        raise forbidden("That confirmation is wrong, for something else, already used, or older than five minutes.")
