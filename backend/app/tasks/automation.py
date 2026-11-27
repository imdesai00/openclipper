"""Celery entry points for automation: the periodic tick and webhook delivery. Thin: all logic is in services/."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from redis import Redis as SyncRedis
from redis.asyncio import Redis
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.session import make_engine, make_sessionmaker
from app.security.crypto import Vault
from app.services import automation, notifications
from app.tasks.celery_app import celery_app

log = logging.getLogger("openclipper.automation")
LOCK = "automation:tick"


async def _tick() -> dict[str, Any]:
    settings = get_settings()
    engine = make_engine(settings.database_url, poolclass=NullPool)
    redis = Redis.from_url(settings.redis_url)
    sync_redis = SyncRedis.from_url(settings.redis_url)
    try:
        # Two ticks must never move the same run at once (a slow tick can overlap the next beat).
        if not await redis.set(LOCK, "1", nx=True, ex=300):
            return {"skipped": True}
        try:
            ctx = automation.Ctx(make_sessionmaker(engine), redis, sync_redis, settings, datetime.now(UTC))
            res = await automation.tick(ctx)
            return {"paused": res.paused, "halted": res.halted, "started": res.started, "advanced": res.advanced}
        finally:
            await redis.delete(LOCK)
    finally:
        sync_redis.close()
        await redis.aclose()
        await engine.dispose()


@celery_app.task(name="automation.tick")
def tick() -> dict[str, Any]:
    return asyncio.run(_tick())


async def _deliver(notification_id: str) -> str:
    settings = get_settings()
    engine = make_engine(settings.database_url, poolclass=NullPool)
    try:
        async with make_sessionmaker(engine)() as session:
            return await notifications.deliver_webhook(
                session, Vault.from_settings(settings), settings, uuid.UUID(notification_id)
            )
    finally:
        await engine.dispose()


@celery_app.task(name="notify.deliver")
def deliver(notification_id: str) -> str:
    return asyncio.run(_deliver(notification_id))
