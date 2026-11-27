from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from redis import Redis as SyncRedis

from app.api.deps import CurrentUser, DbDep, RedisDep, SettingsDep, client_ip, require_role
from app.db.models import User
from app.schemas.automation import CapsIn, DecisionIn, PauseIn, RuleIn, StartRunIn, WebhookIn
from app.security.crypto import Vault
from app.services import automation as svc
from app.services import automation_settings, notifications

router = APIRouter(tags=["automation"])
AdminDep = Annotated[User, Depends(require_role("admin"))]


def _body(b: RuleIn) -> dict[str, Any]:
    return b.model_dump(exclude_unset=True, exclude_none=True)


@router.get("/projects/{project_id}/automation/rules")
async def list_rules(project_id: uuid.UUID, user: CurrentUser, session: DbDep) -> list[dict[str, Any]]:
    return [svc.rule_out(r) for r in await svc.list_rules(session, user, project_id)]


@router.post("/projects/{project_id}/automation/rules", status_code=201)
async def create_rule(
    project_id: uuid.UUID, body: RuleIn, request: Request, user: CurrentUser, session: DbDep
) -> dict[str, Any]:
    return svc.rule_out(await svc.create_rule(session, user, project_id, _body(body), client_ip(request)))


@router.get("/automation/rules/{rule_id}")
async def get_rule(rule_id: uuid.UUID, user: CurrentUser, session: DbDep) -> dict[str, Any]:
    return svc.rule_out(await svc.get_rule(session, user, rule_id))


@router.put("/automation/rules/{rule_id}")
async def update_rule(
    rule_id: uuid.UUID, body: RuleIn, request: Request, user: CurrentUser, session: DbDep
) -> dict[str, Any]:
    return svc.rule_out(await svc.update_rule(session, user, rule_id, _body(body), client_ip(request)))


@router.delete("/automation/rules/{rule_id}", status_code=204)
async def delete_rule(rule_id: uuid.UUID, request: Request, user: CurrentUser, session: DbDep) -> Response:
    await svc.delete_rule(session, user, rule_id, client_ip(request))
    return Response(status_code=204)


@router.get("/automation/rules/{rule_id}/runs")
async def list_runs(rule_id: uuid.UUID, user: CurrentUser, session: DbDep) -> list[dict[str, Any]]:
    return await svc.list_runs(session, user, rule_id)


@router.post("/automation/rules/{rule_id}/runs", status_code=201)
async def start_run(
    rule_id: uuid.UUID, body: StartRunIn, request: Request, user: CurrentUser, session: DbDep
) -> dict[str, Any]:
    run = await svc.start_run(session, user, rule_id, body.source_id, client_ip(request))
    return await svc.get_run(session, user, run.id)


@router.get("/automation/runs/{run_id}")
async def get_run(run_id: uuid.UUID, user: CurrentUser, session: DbDep) -> dict[str, Any]:
    return await svc.get_run(session, user, run_id)


@router.post("/automation/runs/{run_id}/cancel", status_code=204)
async def cancel_run(
    run_id: uuid.UUID, request: Request, user: CurrentUser, session: DbDep, settings: SettingsDep
) -> Response:
    sync_redis = SyncRedis.from_url(settings.redis_url)
    try:
        await svc.cancel_run(session, sync_redis, user, run_id, client_ip(request))
    finally:
        sync_redis.close()
    return Response(status_code=204)


@router.post("/automation/runs/{run_id}/retry")
async def retry_run(run_id: uuid.UUID, request: Request, user: CurrentUser, session: DbDep) -> dict[str, Any]:
    run = await svc.retry_run(session, user, run_id, client_ip(request))
    return await svc.get_run(session, user, run.id)


@router.post("/automation/runs/{run_id}/approve")
async def approve_run(
    run_id: uuid.UUID, body: DecisionIn, request: Request, user: CurrentUser, session: DbDep
) -> dict[str, Any]:
    run = await svc.decide_run(session, user, run_id, True, body.note, client_ip(request))
    return await svc.get_run(session, user, run.id)


@router.post("/automation/runs/{run_id}/reject")
async def reject_run(
    run_id: uuid.UUID, body: DecisionIn, request: Request, user: CurrentUser, session: DbDep
) -> dict[str, Any]:
    run = await svc.decide_run(session, user, run_id, False, body.note, client_ip(request))
    return await svc.get_run(session, user, run.id)


# ---------------------------------------------------------------------------------------- global switches
@router.get("/automation/status")
async def status(user: CurrentUser, session: DbDep) -> dict[str, Any]:
    """What every signed-in person needs to know: is automation paused, and why."""
    cfg = await automation_settings.get(session)
    return {"paused": cfg["paused"], "pause_reason": cfg["pause_reason"], "paused_at": cfg["paused_at"]}


async def _settings_view(session: Any) -> dict[str, Any]:
    cfg = await automation_settings.get(session)
    day, month, unpriced = await automation_settings.spend(session, datetime.now(UTC), unpriced_since_month=True)
    return {
        **cfg,
        **await notifications.webhook_state(session),
        "spent_day": str(day),
        "spent_month": str(month),
        "unpriced_calls_this_month": unpriced,
    }


@router.get("/automation/settings")
async def get_settings_view(admin: AdminDep, session: DbDep) -> dict[str, Any]:
    return await _settings_view(session)


@router.put("/automation/settings")
async def put_caps(body: CapsIn, request: Request, admin: AdminDep, session: DbDep) -> dict[str, Any]:
    await automation_settings.update_caps(session, admin, body.model_dump(exclude_unset=True), client_ip(request))
    return await _settings_view(session)


@router.post("/automation/pause-all")
async def pause_all(
    body: PauseIn, request: Request, admin: AdminDep, session: DbDep, redis: RedisDep, settings: SettingsDep
) -> dict[str, Any]:
    cfg = await automation_settings.set_paused(session, admin, True, body.reason, client_ip(request))
    sync_redis = SyncRedis.from_url(settings.redis_url)
    try:
        ctx = svc.Ctx(request.app.state.sessionmaker, redis, sync_redis, settings, datetime.now(UTC))
        halted = await svc.halt_running(
            ctx, "Automation was paused by an admin" + (f": {cfg['pause_reason']}" if cfg["pause_reason"] else ".")
        )
    finally:
        sync_redis.close()
    return {"paused": True, "halted_runs": halted}


@router.post("/automation/resume")
async def resume(request: Request, admin: AdminDep, session: DbDep) -> dict[str, Any]:
    await automation_settings.set_paused(session, admin, False, None, client_ip(request))
    return {"paused": False}


@router.put("/automation/webhook")
async def put_webhook(body: WebhookIn, request: Request, admin: AdminDep, session: DbDep) -> dict[str, Any]:
    vault: Vault = request.app.state.vault
    return await notifications.set_webhook(session, vault, admin, body.url, client_ip(request))


@router.post("/automation/webhook/test", status_code=202)
async def test_webhook(request: Request, admin: AdminDep, session: DbDep) -> dict[str, Any]:
    vault: Vault = request.app.state.vault
    nid = await notifications.send_test(session, vault, admin, client_ip(request))
    notifications.schedule_webhook(nid)
    return {"notification_id": str(nid)}


# ---------------------------------------------------------------------------------------- notifications
@router.get("/notifications")
async def list_notifications(user: CurrentUser, session: DbDep) -> dict[str, Any]:
    items, unread = await notifications.list_for(session, user)
    return {"items": [notifications.out(n) for n in items], "unread": unread}


@router.post("/notifications/read-all", status_code=204)
async def read_all(user: CurrentUser, session: DbDep) -> Response:
    await notifications.mark_read(session, user, None)
    return Response(status_code=204)


@router.post("/notifications/{notification_id}/read", status_code=204)
async def read_one(notification_id: uuid.UUID, user: CurrentUser, session: DbDep) -> Response:
    await notifications.mark_read(session, user, notification_id)
    return Response(status_code=204)
