"""Live sessions: making and ending them, who may publish, the live transcript, and cutting a clip from the buffer.
The recording itself is done by the live worker (`app/live/`); this module is what the API and the worker share."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import LiveSegment, LiveSession, LiveTranscriptSegment, ProcessingJob, User, VideoSource
from app.errors import AppError, not_found
from app.pipeline.registry import ANALYZE
from app.security.ssrf import UnsafeUrlError, check_url
from app.services import audit, ingest_settings, jobs
from app.services import live_logic as ll
from app.services.access import Need, require_project
from app.services.sources import _new_source

HEARTBEAT = "live:heartbeat"


def _now() -> datetime:
    return datetime.now(UTC)


async def worker_running(redis: Redis) -> bool:
    return bool(await redis.exists(HEARTBEAT))


async def out(session: AsyncSession, s: LiveSession, settings: Settings) -> dict[str, Any]:
    agg = (
        await session.execute(
            select(func.count(), func.min(LiveSegment.start_ms), func.max(LiveSegment.end_ms)).where(
                LiveSegment.session_id == s.id
            )
        )
    ).one()
    host = settings.rtmp_public_host
    return {
        "id": str(s.id),
        "project_id": str(s.project_id),
        "title": s.title,
        "kind": s.kind,
        "origin_url": s.origin_url,
        "status": s.status,
        "error": s.error,
        "end_requested": s.end_requested,
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "ended_at": s.ended_at.isoformat() if s.ended_at else None,
        "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
        "created_at": s.created_at.isoformat(),
        "timeline_ms": int(s.timeline_ms),
        "buffer": {
            "segments": int(agg[0]),
            "from_ms": int(agg[1]) if agg[1] is not None else None,
            "to_ms": int(agg[2]) if agg[2] is not None else None,
        },
        "window_minutes": s.window_minutes,
        "transcript_until_ms": int(s.transcript_until_ms),
        "transcript_note": s.transcript_note,
        "rtmp_server": f"rtmp://{host}/live" if s.kind == "rtmp" else None,
        "stream_name": str(s.id)
        if s.kind == "rtmp"
        else None,  # the key is this plus "?key=" and the secret, shown once
    }


async def _owned(session: AsyncSession, user: User, session_id: uuid.UUID, need: Need) -> LiveSession:
    s = await session.get(LiveSession, session_id)
    if s is None:
        raise not_found("Live session")
    await require_project(session, user, s.project_id, need)
    return s


async def create(
    session: AsyncSession,
    redis: Redis,
    settings: Settings,
    user: User,
    project_id: uuid.UUID,
    body: dict[str, Any],
    ip: str | None,
) -> tuple[LiveSession, str | None]:
    """Make a session. Returns it and, for an OBS session, the stream secret (the only time it exists in the clear)."""
    await require_project(session, user, project_id, Need.WRITE)
    kind = body.get("kind")
    if kind not in ll.KINDS:
        raise AppError("invalid_kind", "A live session is either an OBS (RTMP) stream or a link.", 400)
    title = str(body.get("title") or "").strip()[:200] or ("OBS stream" if kind == "rtmp" else "Live link")
    if not await worker_running(redis):
        raise AppError(
            "live_unavailable",
            "The live service is not running. Start it with: docker compose --profile live up -d",
            503,
        )
    active = (
        await session.execute(select(func.count()).select_from(LiveSession).where(LiveSession.status.in_(ll.ACTIVE)))
    ).scalar_one()
    if not ll.budget_ok(int(active), settings.live_max_sessions):
        raise AppError(
            "live_capacity",
            f"{settings.live_max_sessions} live session(s) are already running, which is the limit on this server. "
            "End one first, or ask an admin to raise LIVE_MAX_SESSIONS.",
            409,
        )
    url: str | None = None
    secret: str | None = None
    if kind == "link":
        if not body.get("attested"):
            raise AppError(
                "attestation_required", "Confirm that you own this content or have permission to use it", 400
            )
        state = await ingest_settings.get_state(session, redis)
        if not state.enabled:
            raise AppError(
                "ingest_disabled", "Link recording is turned off. An admin can enable link downloads in Settings.", 403
            )
        url = str(body.get("url") or "").strip()
        if urlsplit(url).scheme not in ("http", "https"):
            raise AppError("invalid_url", "Paste the web address of the live stream.", 400)
        try:
            check_url(url, allow_private=settings.direct_url_allow_private)
        except UnsafeUrlError as exc:
            raise AppError(exc.code, exc.message, 400) from exc
    else:
        secret = ll.new_secret()
    row = LiveSession(
        project_id=project_id,
        created_by=user.id,
        title=title,
        kind=kind,
        origin_url=url,
        secret_hash=ll.hash_secret(secret) if secret else None,
        status="waiting",
        window_minutes=settings.live_window_minutes,
    )
    session.add(row)
    await session.flush()
    audit.record(
        session,
        "live.created",
        actor_id=user.id,
        target_type="live_session",
        target_id=str(row.id),
        details={"kind": kind},
        ip=ip,
    )
    await session.commit()
    await session.refresh(row)
    return row, secret


async def end(session: AsyncSession, user: User, session_id: uuid.UUID, ip: str | None) -> LiveSession:
    s = await _owned(session, user, session_id, Need.WRITE)
    if s.status in ("ended", "failed"):
        return s
    s.end_requested = True
    if s.status == "waiting":  # nothing was ever recorded: no need to wait for the worker
        s.status, s.ended_at = "ended", _now()
    audit.record(
        session, "live.end_requested", actor_id=user.id, target_type="live_session", target_id=str(s.id), ip=ip
    )
    await session.commit()
    await session.refresh(s)
    return s


async def delete(session: AsyncSession, user: User, session_id: uuid.UUID, ip: str | None) -> None:
    s = await _owned(session, user, session_id, Need.WRITE)
    if s.status in ll.ACTIVE:
        raise AppError("live_active", "End the session first.", 409)
    audit.record(session, "live.deleted", actor_id=user.id, target_type="live_session", target_id=str(s.id), ip=ip)
    await session.delete(s)  # the buffer folder is swept by the worker
    await session.commit()


async def list_for_project(session: AsyncSession, user: User, project_id: uuid.UUID) -> list[LiveSession]:
    await require_project(session, user, project_id, Need.READ)
    q = (
        select(LiveSession)
        .where(LiveSession.project_id == project_id)
        .order_by(LiveSession.created_at.desc())
        .limit(50)
    )
    return list((await session.execute(q)).scalars())


async def get(session: AsyncSession, user: User, session_id: uuid.UUID) -> LiveSession:
    return await _owned(session, user, session_id, Need.READ)


async def transcript(
    session: AsyncSession, user: User, session_id: uuid.UUID, after_ms: int = 0, limit: int = 500
) -> list[dict[str, Any]]:
    s = await _owned(session, user, session_id, Need.READ)
    q = (
        select(LiveTranscriptSegment)
        .where(LiveTranscriptSegment.session_id == s.id, LiveTranscriptSegment.start_ms > after_ms)
        .order_by(LiveTranscriptSegment.start_ms)
        .limit(max(1, min(limit, 2000)))
    )
    return [
        {"start_ms": int(t.start_ms), "end_ms": int(t.end_ms), "text": t.text}
        for t in (await session.execute(q)).scalars()
    ]


async def segments_of(session: AsyncSession, session_id: uuid.UUID) -> list[ll.Seg]:
    rows = (
        await session.execute(
            select(LiveSegment).where(LiveSegment.session_id == session_id).order_by(LiveSegment.start_ms)
        )
    ).scalars()
    return [ll.Seg(r.name, int(r.start_ms), int(r.end_ms)) for r in rows]


async def request_cut(
    session: AsyncSession, user: User, session_id: uuid.UUID, body: dict[str, Any], ip: str | None
) -> tuple[VideoSource, ProcessingJob, ll.CutPlan]:
    """Cut a range of the buffer into a normal video of the project. The stream keeps recording."""
    s = await _owned(session, user, session_id, Need.WRITE)
    segs = await segments_of(session, s.id)
    try:
        if body.get("last_seconds") is not None:
            start, end = ll.last_n(segs, max(1, int(body["last_seconds"])))
        else:
            start, end = int(body["start_ms"]), int(body["end_ms"])
        plan = ll.plan_cut(segs, start, end)
    except (ll.CutError, KeyError, TypeError, ValueError) as exc:
        msg = (
            str(exc)
            if isinstance(exc, ll.CutError)
            else "Say which part to cut: the last N seconds, or a start and end."
        )
        raise AppError("invalid_cut", msg, 400) from exc

    def stamp(ms: int) -> str:
        return f"{ms // 60000}:{ms // 1000 % 60:02d}"

    title = (str(body.get("title") or "").strip() or f"{s.title}, {stamp(plan.start_ms)} to {stamp(plan.end_ms)}")[:200]
    src = await _new_source(
        session, user, s.project_id, kind="live_cut", title=title, origin_url=None, filename=None, ip=ip
    )
    params = {
        "cut": True,
        "session_id": str(s.id),
        "names": plan.names,
        "trim_start_ms": plan.trim_start_ms,
        "duration_ms": plan.duration_ms,
        "start_ms": plan.start_ms,
        "end_ms": plan.end_ms,
    }
    job = await jobs.create_job(session, src, user.id, kind=ANALYZE, params=params)
    audit.record(
        session,
        "live.cut",
        actor_id=user.id,
        target_type="live_session",
        target_id=str(s.id),
        details={"source_id": str(src.id), "start_ms": plan.start_ms, "end_ms": plan.end_ms},
        ip=ip,
    )
    await session.commit()
    jobs.dispatch(job.id, await jobs.pending_stages(session, job.id), src.kind)
    return src, job, plan


def authorise_publish_or_read(row: LiveSession | None, body: dict[str, Any], settings: Settings) -> tuple[bool, str]:
    """The answer to MediaMTX's 'may this connection publish / read?' (pure decision in live_logic)."""
    req = ll.AuthRequest.parse(body)
    view = (
        ll.SessionView(str(row.id), row.status, row.secret_hash or "", row.end_requested)
        if row and row.secret_hash
        else None
    )
    return ll.authorise(req, view, ll.worker_password(settings.jwt_secret.get_secret_value()))
