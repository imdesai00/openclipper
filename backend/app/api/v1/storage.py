"""Storage and retention: usage, the policy, dry-run and real cleanup, the trash, the orphan sweep. Admin only, except a
project owner setting their own project's lifetimes."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DbDep, StorageDep, client_ip, require_role
from app.db.models import User
from app.services import retention as svc

router = APIRouter(tags=["storage"])
AdminDep = Annotated[User, Depends(require_role("admin"))]


class PolicyIn(BaseModel):
    enabled: bool | None = None
    grace_days: int | None = None
    ttl_days: dict[str, int | None] | None = None
    quota_bytes: int | str | None = Field(default=None)


class CleanupIn(BaseModel):
    dry_run: bool = True  # a run that deletes must say so


class RestoreIn(BaseModel):
    asset_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class ProjectRetentionIn(BaseModel):
    ttl_days: dict[str, int | None]


@router.get("/storage/report")
async def report(admin: AdminDep, session: DbDep) -> dict[str, Any]:
    return await svc.report(session)


@router.put("/storage/policy")
async def put_policy(body: PolicyIn, request: Request, admin: AdminDep, session: DbDep) -> dict[str, Any]:
    data = body.model_dump(exclude_unset=True)
    if "quota_bytes" in data and data["quota_bytes"] is None:
        data["quota_bytes"] = None  # explicit null clears the limit
    await svc.save_policy(session, admin, data, client_ip(request))
    await svc.check_quota(session)  # a new limit that is already nearly full warns now, not at the next hourly run
    return await svc.report(session)


@router.post("/storage/cleanup")
async def cleanup(
    body: CleanupIn, request: Request, admin: AdminDep, session: DbDep, storage: StorageDep
) -> dict[str, Any]:
    return await svc.run_cleanup(session, storage, dry_run=body.dry_run, actor=admin, ip=client_ip(request))


@router.get("/storage/trash")
async def trash(admin: AdminDep, session: DbDep) -> list[dict[str, Any]]:
    return await svc.trash(session)


@router.post("/storage/trash/restore")
async def restore(
    body: RestoreIn, request: Request, admin: AdminDep, session: DbDep, storage: StorageDep
) -> dict[str, Any]:
    return await svc.restore(session, storage, admin, body.asset_ids, client_ip(request))


@router.post("/storage/orphans")
async def orphans(
    body: CleanupIn, request: Request, admin: AdminDep, session: DbDep, storage: StorageDep
) -> dict[str, Any]:
    return await svc.sweep_orphans(session, storage, dry_run=body.dry_run, actor=admin, ip=client_ip(request))


@router.get("/projects/{project_id}/retention")
async def get_project_retention(project_id: uuid.UUID, user: CurrentUser, session: DbDep) -> dict[str, Any]:
    from app.services.access import Need, require_project

    await require_project(session, user, project_id, Need.READ)
    return {
        "overrides": await svc.project_overrides(session, project_id),
        "global": (await svc.get_policy(session))["ttl_days"],
    }


@router.put("/projects/{project_id}/retention")
async def put_project_retention(
    project_id: uuid.UUID, body: ProjectRetentionIn, request: Request, user: CurrentUser, session: DbDep
) -> dict[str, Any]:
    return {"overrides": await svc.set_project_override(session, user, project_id, body.ttl_days, client_ip(request))}
