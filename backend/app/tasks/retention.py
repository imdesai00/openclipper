"""Hourly: warn about a full disk, and clean up if (and only if) an admin has switched retention on."""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.session import make_engine, make_sessionmaker
from app.services import retention
from app.services.storage import build_storage
from app.tasks.celery_app import celery_app


async def _run() -> dict[str, Any]:
    settings = get_settings()
    engine = make_engine(settings.database_url, poolclass=NullPool)
    try:
        async with make_sessionmaker(engine)() as session:
            level = await retention.check_quota(session)
            policy = await retention.get_policy(session)
            if not policy["enabled"]:
                return {"enabled": False, "quota_level": level}  # off means off: nothing is deleted
            res = await retention.run_cleanup(session, build_storage(settings), dry_run=False, actor=None)
            return {"enabled": True, "quota_level": level, "expired": res["expired_now"], "purged": res["purged_now"]}
    finally:
        await engine.dispose()


@celery_app.task(name="retention.run")
def run() -> dict[str, Any]:
    return asyncio.run(_run())
