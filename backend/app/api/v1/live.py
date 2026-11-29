from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field
from starlette.requests import ClientDisconnect

from app.api.deps import CurrentUser, DbDep, RedisDep, SettingsDep, client_ip
from app.api.presenters import job_out
from app.db.models import LiveSession
from app.services import jobs as jobs_svc
from app.services import live as svc
from app.services import live_logic as ll

router = APIRouter(tags=["live"])


class CreateIn(BaseModel):
    kind: str
    title: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=2000)
    attested: bool = False


class CutIn(BaseModel):
    last_seconds: int | None = Field(default=None, ge=1, le=1800)
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, gt=0)
    title: str | None = Field(default=None, max_length=200)


@router.post("/projects/{project_id}/live", status_code=201)
async def create(
    project_id: uuid.UUID,
    body: CreateIn,
    request: Request,
    user: CurrentUser,
    session: DbDep,
    redis: RedisDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    row, secret = await svc.create(session, redis, settings, user, project_id, body.model_dump(), client_ip(request))
    data = await svc.out(session, row, settings)
    if secret:  # the one time the secret exists in the clear
        server, key = ll.publish_url(settings.rtmp_public_host, str(row.id), secret)
        data["publish"] = {"server": server, "stream_key": key}
    return data


@router.get("/projects/{project_id}/live")
async def list_sessions(
    project_id: uuid.UUID, user: CurrentUser, session: DbDep, settings: SettingsDep, redis: RedisDep
) -> dict[str, Any]:
    rows = await svc.list_for_project(session, user, project_id)
    return {
        "items": [await svc.out(session, r, settings) for r in rows],
        "service_running": await svc.worker_running(redis),
        "max_sessions": settings.live_max_sessions,
    }


@router.get("/live/{session_id}")
async def get(session_id: uuid.UUID, user: CurrentUser, session: DbDep, settings: SettingsDep) -> dict[str, Any]:
    return await svc.out(session, await svc.get(session, user, session_id), settings)


@router.post("/live/{session_id}/end")
async def end(
    session_id: uuid.UUID, request: Request, user: CurrentUser, session: DbDep, settings: SettingsDep
) -> dict[str, Any]:
    return await svc.out(session, await svc.end(session, user, session_id, client_ip(request)), settings)


@router.delete("/live/{session_id}", status_code=204)
async def delete(session_id: uuid.UUID, request: Request, user: CurrentUser, session: DbDep) -> Response:
    await svc.delete(session, user, session_id, client_ip(request))
    return Response(status_code=204)


@router.get("/live/{session_id}/transcript")
async def transcript(
    session_id: uuid.UUID, user: CurrentUser, session: DbDep, after_ms: int = Query(0, ge=0)
) -> dict[str, Any]:
    return {"segments": await svc.transcript(session, user, session_id, after_ms)}


@router.post("/live/{session_id}/cut", status_code=202)
async def cut(
    session_id: uuid.UUID, body: CutIn, request: Request, user: CurrentUser, session: DbDep
) -> dict[str, Any]:
    src, job, plan = await svc.request_cut(
        session, user, session_id, body.model_dump(exclude_none=True), client_ip(request)
    )
    return {
        "source_id": str(src.id),
        "job": job_out(*(await jobs_svc.get_job(session, job.id))).model_dump(mode="json"),
        "range": {
            "start_ms": plan.start_ms,
            "end_ms": plan.end_ms,
            "duration_ms": plan.duration_ms,
            "gaps_ms": plan.gaps_ms,
            "clamped": plan.clamped,
        },
    }


@router.post("/live/auth")
async def mediamtx_auth(request: Request, session: DbDep, settings: SettingsDep) -> Response:
    """MediaMTX asks this before it lets anyone publish or read. Only MediaMTX, on the internal network, may call it:
    anything that came through a proxy (and so carries a forwarded-for header) is refused, and nginx hides this path."""
    if request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"):
        return Response(status_code=403)
    try:
        body = await request.json()
    except (ValueError, ClientDisconnect):
        return Response(status_code=400)
    if not isinstance(body, dict):
        return Response(status_code=400)
    sid = ll.session_id_of(str(body.get("path") or ""))
    row: LiveSession | None = None
    if sid:
        try:
            row = await session.get(LiveSession, uuid.UUID(sid))
        except ValueError:
            row = None
    ok, _ = svc.authorise_publish_or_read(row, body, settings)
    return Response(status_code=200 if ok else 403)
