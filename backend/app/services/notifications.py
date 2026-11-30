"""In-app notifications, plus an optional webhook for the events that need attention (DECISIONS D-075).

The webhook URL is a secret (many chat services put the token in it): it is stored encrypted, the API only ever
returns a mask, and it never appears in an error message or a log line."""

from __future__ import annotations

import asyncio
import base64
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Notification, Setting, User
from app.errors import AppError, not_found
from app.security.crypto import Sealed, Vault, mask
from app.security.ssrf import UnsafeUrlError, check_url
from app.services import audit

KEY = "notify"
AAD = b"notify-webhook"
# Only things a person has to act on go to the webhook; "ready for approval" stays in the app.
WEBHOOK_KINDS = frozenset(
    {"automation_failed", "automation_halted", "automation_paused", "storage_warning", "webhook_test"}
)


async def _row(session: AsyncSession, *, lock: bool = False) -> Setting | None:
    q = select(Setting).where(Setting.scope == "global", Setting.key == KEY)
    return (await session.execute(q.with_for_update() if lock else q)).scalar_one_or_none()


async def webhook_state(session: AsyncSession) -> dict[str, Any]:
    row = await _row(session)
    hook = (row.value if row else {}).get("webhook")
    return {"webhook_configured": bool(hook), "webhook_mask": hook["mask"] if hook else None}


async def set_webhook(
    session: AsyncSession, vault: Vault, actor: User, url: str | None, ip: str | None
) -> dict[str, Any]:
    """Save or clear (None / empty) the webhook. A bad or unsafe address is refused now, not on the first failure."""
    row = await _row(session, lock=True)
    if url is None or not url.strip():
        value: dict[str, Any] = {"webhook": None}
    else:
        try:
            check_url(url, allow_private=_allow_private())
        except UnsafeUrlError as exc:
            raise AppError("invalid_webhook", exc.message, 400) from exc
        sealed = vault.encrypt(url.strip(), AAD)
        value = {
            "webhook": {
                "ciphertext": base64.b64encode(sealed.ciphertext).decode(),
                "wrapped_dek": base64.b64encode(sealed.wrapped_dek).decode(),
                "key_version": sealed.key_version,
                "mask": mask(url.strip()),
            }
        }
    if row is None:
        session.add(Setting(scope="global", key=KEY, value=value))
    else:
        row.value = value
    audit.record(
        session, "settings.webhook_updated", actor_id=actor.id, details={"configured": bool(value["webhook"])}, ip=ip
    )
    await session.commit()
    return await webhook_state(session)


def _allow_private() -> bool:
    from app.config import get_settings

    return get_settings().direct_url_allow_private


async def _url(session: AsyncSession, vault: Vault) -> str | None:
    row = await _row(session)
    hook = (row.value if row else {}).get("webhook")
    if not hook:
        return None
    sealed = Sealed(base64.b64decode(hook["ciphertext"]), base64.b64decode(hook["wrapped_dek"]), hook["key_version"])
    return vault.decrypt(sealed, AAD)


async def emit(
    session: AsyncSession, user_ids: list[uuid.UUID], kind: str, title: str, body: str, link: str | None = None
) -> list[uuid.UUID]:
    """Add one notification per person (caller commits). Returns their ids; the first one carries the webhook."""
    ids: list[uuid.UUID] = []
    for uid in dict.fromkeys(user_ids):
        n = Notification(user_id=uid, kind=kind, title=title[:200], body=body, link=link)
        session.add(n)
        await session.flush()
        ids.append(n.id)
    return ids


def wants_webhook(kind: str) -> bool:
    return kind in WEBHOOK_KINDS


def schedule_webhook(notification_id: uuid.UUID) -> None:
    """Hand delivery to a worker so a slow webhook never holds up the thing that raised the event."""
    from app.tasks.celery_app import celery_app

    celery_app.send_task("notify.deliver", args=[str(notification_id)], queue="default")


async def deliver_webhook(
    session: AsyncSession,
    vault: Vault,
    settings: Settings,
    notification_id: uuid.UUID,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """One attempt. Records `sent` or `failed` (with a reason that never contains the URL) and returns the status."""
    n = await session.get(Notification, notification_id)
    if n is None:
        return "missing"
    url = await _url(session, vault)
    if url is None:
        return "not_configured"
    status, err = "sent", None
    try:
        await asyncio.to_thread(check_url, url, allow_private=settings.direct_url_allow_private)
        payload = {
            "event": n.kind,
            "title": n.title,
            "body": n.body,
            "link": n.link,
            "text": f"{n.title}: {n.body}",  # Slack-style
            "content": f"**{n.title}**\n{n.body}",  # Discord-style
            "at": datetime.now(UTC).isoformat(),
        }
        async with httpx.AsyncClient(timeout=8, follow_redirects=False, transport=transport) as client:
            r = await client.post(url, json=payload, headers={"User-Agent": "OpenClipper"})
        if not 200 <= r.status_code < 300:
            status, err = "failed", f"The webhook answered HTTP {r.status_code}."
    except UnsafeUrlError as exc:
        status, err = "failed", f"The webhook address is not allowed: {exc.message}."
    except httpx.HTTPError as exc:
        status, err = "failed", f"Could not reach the webhook ({type(exc).__name__})."
    n.webhook_status, n.webhook_error = status, err
    await session.commit()
    return status


async def send_test(session: AsyncSession, vault: Vault, actor: User, ip: str | None) -> uuid.UUID:
    if await _url(session, vault) is None:
        raise AppError("no_webhook", "Save a webhook address first.", 409)
    (nid,) = await emit(
        session, [actor.id], "webhook_test", "OpenClipper test", "If you can read this, the webhook works."
    )
    audit.record(session, "settings.webhook_tested", actor_id=actor.id, ip=ip)
    await session.commit()
    return nid


def out(n: Notification) -> dict[str, Any]:
    return {
        "id": str(n.id),
        "kind": n.kind,
        "title": n.title,
        "body": n.body,
        "link": n.link,
        "created_at": n.created_at.isoformat(),
        "read": n.read_at is not None,
        "webhook_status": n.webhook_status,
        "webhook_error": n.webhook_error,
    }


async def list_for(session: AsyncSession, user: User, *, limit: int = 50) -> tuple[list[Notification], int]:
    rows = (
        (
            await session.execute(
                select(Notification)
                .where(Notification.user_id == user.id)
                .order_by(Notification.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    unread = (
        await session.execute(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        )
    ).scalar_one()
    return list(rows), int(unread)


async def mark_read(session: AsyncSession, user: User, notification_id: uuid.UUID | None) -> int:
    """One notification, or all of the user's. Only ever your own."""
    q = (
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=func.now())
    )
    if notification_id is not None:
        owned = await session.get(Notification, notification_id)
        if owned is None or owned.user_id != user.id:
            raise not_found("Notification")
        q = q.where(Notification.id == notification_id)
    res = await session.execute(q)
    await session.commit()
    return int(res.rowcount or 0)  # type: ignore[attr-defined]
