"""Retention, trash, orphan sweep and quota (SPEC §6.N; D-091 to D-094).

Nothing here deletes by itself unless an admin has switched retention on. Everything that deletes can be run as a
dry run that returns the same plan without touching anything. Expired files are first hidden (soft delete) and
removed for good only after the trash period. Files in use are never touched."""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AssetLease,
    JobStage,
    MediaAsset,
    ProcessingJob,
    Project,
    RetentionPolicy,
    Setting,
    User,
    VideoSource,
)
from app.errors import AppError
from app.ports.storage import StorageBackend
from app.services import audit, notifications
from app.services import retention_logic as rl
from app.services.access import Need, require_project

log = logging.getLogger("openclipper.retention")
KEY = "retention"
LAST_RUN = "retention_last_run"
QUOTA_STATE = "retention_quota_level"
ACTIVE_JOB = ("queued", "running")
MAX_LISTED = 500  # a plan can name more files than a person can read; the totals are always complete


def _now() -> datetime:
    return datetime.now(UTC)


async def _setting(session: AsyncSession, key: str, *, lock: bool = False) -> Setting | None:
    q = select(Setting).where(Setting.scope == "global", Setting.key == key)
    return (await session.execute(q.with_for_update() if lock else q)).scalar_one_or_none()


async def _put(session: AsyncSession, key: str, value: Any) -> None:
    row = await _setting(session, key, lock=True)
    if row is None:
        session.add(Setting(scope="global", key=key, value=value))
    else:
        row.value = value


# ------------------------------------------------------------------------------------------------- policy
async def get_policy(session: AsyncSession) -> dict[str, Any]:
    row = await _setting(session, KEY)
    return rl.validate_policy({}, row.value if row else None)


async def save_policy(session: AsyncSession, actor: User, body: dict[str, Any], ip: str | None) -> dict[str, Any]:
    try:
        new = rl.validate_policy(body, await get_policy(session))
    except rl.PolicyError as exc:
        raise AppError("invalid_policy", str(exc), 400) from exc
    await _put(session, KEY, new)
    audit.record(session, "settings.retention_updated", actor_id=actor.id, details=new, ip=ip)
    await session.commit()
    return new


async def project_overrides(session: AsyncSession, project_id: uuid.UUID) -> dict[str, int]:
    q = select(RetentionPolicy.kind, RetentionPolicy.ttl_days).where(RetentionPolicy.project_id == project_id)
    return {k: v for k, v in (await session.execute(q)).all()}


async def set_project_override(
    session: AsyncSession, user: User, project_id: uuid.UUID, ttl_days: dict[str, int | None], ip: str | None
) -> dict[str, int]:
    """A project owner (or an admin) sets how long this project's own files live. null removes the override."""
    await require_project(session, user, project_id, Need.OWNER)
    bad = set(ttl_days) - set(rl.POLICY_KINDS)
    if bad:
        raise AppError("invalid_policy", f"Unknown kinds: {', '.join(sorted(bad))}.", 400)
    cur = {
        r.kind: r
        for r in (
            await session.execute(select(RetentionPolicy).where(RetentionPolicy.project_id == project_id))
        ).scalars()
    }
    for kind, days in ttl_days.items():
        if days is None:
            if kind in cur:
                await session.delete(cur[kind])
            continue
        try:
            n = int(days)
        except (TypeError, ValueError):
            raise AppError("invalid_policy", "Days must be a whole number.", 400) from None
        if not 1 <= n <= rl.MAX_DAYS:
            raise AppError("invalid_policy", f"Days must be 1 to {rl.MAX_DAYS}.", 400)
        if kind in cur:
            cur[kind].ttl_days = n
        else:
            session.add(RetentionPolicy(project_id=project_id, kind=kind, ttl_days=n))
    audit.record(
        session,
        "project.retention_updated",
        actor_id=user.id,
        target_type="project",
        target_id=str(project_id),
        details=ttl_days,
        ip=ip,
    )
    await session.commit()
    return await project_overrides(session, project_id)


# ------------------------------------------------------------------------------------------------- planning
@dataclass
class Item:
    asset_id: str
    project_id: str
    kind: str
    policy_kind: str
    size_bytes: int
    created_at: str
    storage_key: str
    why: str = ""

    def out(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if k != "storage_key"}


@dataclass
class Plan:
    now: datetime
    enabled: bool
    expire: list[Item] = field(default_factory=list)  # to be hidden (soft delete)
    purge: list[Item] = field(default_factory=list)  # in the trash past the grace period: to be removed for good
    protected: list[Item] = field(default_factory=list)  # would expire, but must not be touched right now

    def summary(self) -> dict[str, Any]:
        def tot(xs: list[Item]) -> dict[str, int]:
            return {"files": len(xs), "bytes": sum(i.size_bytes for i in xs)}

        return {
            "enabled": self.enabled,
            "expire": tot(self.expire),
            "purge": tot(self.purge),
            "protected": tot(self.protected),
            "expire_items": [i.out() for i in self.expire[:MAX_LISTED]],
            "purge_items": [i.out() for i in self.purge[:MAX_LISTED]],
            "protected_items": [i.out() for i in self.protected[:MAX_LISTED]],
            "truncated": max(len(self.expire), len(self.purge), len(self.protected)) > MAX_LISTED,
        }


async def _busy_projects(session: AsyncSession, now: datetime) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """(assets leased by a running job, projects that have a job queued or running). Both are off limits."""
    leased = set(
        (
            await session.execute(
                select(AssetLease.asset_id)
                .join(ProcessingJob, ProcessingJob.id == AssetLease.job_id)
                .where(AssetLease.expires_at > now, ProcessingJob.status.in_(ACTIVE_JOB))
            )
        ).scalars()
    )
    busy = set(
        (
            await session.execute(
                select(ProcessingJob.project_id).where(ProcessingJob.status.in_(ACTIVE_JOB)).distinct()
            )
        ).scalars()
    )
    return leased, busy


async def build_plan(session: AsyncSession, now: datetime | None = None) -> Plan:
    now = now or _now()
    policy = await get_policy(session)
    plan = Plan(now=now, enabled=bool(policy["enabled"]))
    overrides: dict[uuid.UUID, dict[str, int]] = {}
    for pid, kind, days in (
        await session.execute(select(RetentionPolicy.project_id, RetentionPolicy.kind, RetentionPolicy.ttl_days))
    ).all():
        overrides.setdefault(pid, {})[kind] = days
    leased, busy = await _busy_projects(session, now)

    # What failed jobs left behind: the producing job's finish time decides, not the file's own age.
    failed: dict[uuid.UUID, datetime] = {}
    stages = await session.execute(
        select(JobStage.output_asset_id, ProcessingJob.finished_at)
        .join(ProcessingJob, ProcessingJob.id == JobStage.job_id)
        .where(
            ProcessingJob.status.in_(("failed", "cancelled")),
            JobStage.output_asset_id.is_not(None),
            ProcessingJob.finished_at.is_not(None),
        )
    )
    for asset_id, finished in stages.all():
        if asset_id is not None and finished is not None:
            failed[asset_id] = finished

    rows = (await session.execute(select(MediaAsset).where(MediaAsset.deleted_at.is_(None)))).scalars().all()
    for a in rows:
        pk = rl.KIND_OF_ASSET.get(a.kind)
        if pk is None:
            continue
        ttls = rl.effective_ttls(policy["ttl_days"], overrides.get(a.project_id))
        why = ""
        if pk == "temp" and rl.expired(a.created_at, ttls["temp"], now):
            why = f"temporary file older than {ttls['temp']} day(s)"
        elif a.kind != "original" and a.id in failed and rl.expired(failed[a.id], ttls["failed_job"], now):
            why = f"left by a failed job more than {ttls['failed_job']} day(s) ago"
        elif pk in ("source", "clip", "thumbnail") and rl.expired(a.created_at, ttls[pk], now):
            why = f"{rl.LABELS[pk].lower()} older than {ttls[pk]} day(s)"
        if not why:
            continue
        item = Item(
            str(a.id), str(a.project_id), a.kind, pk, a.size_bytes, a.created_at.isoformat(), a.storage_key, why
        )
        if a.id in leased:
            item.why += "; in use by a running job"
            plan.protected.append(item)
        elif a.project_id in busy:
            item.why += "; a job is running in this project"
            plan.protected.append(item)
        else:
            plan.expire.append(item)

    grace = int(policy["grace_days"])
    trashed = (await session.execute(select(MediaAsset).where(MediaAsset.deleted_at.is_not(None)))).scalars().all()
    for a in trashed:
        assert a.deleted_at is not None
        if not rl.purge_due(a.deleted_at, grace, now):
            continue
        item = Item(
            str(a.id),
            str(a.project_id),
            a.kind,
            rl.KIND_OF_ASSET.get(a.kind, "temp"),
            a.size_bytes,
            a.created_at.isoformat(),
            a.storage_key,
            f"in the trash since {a.deleted_at.date()}",
        )
        (plan.protected if a.id in leased else plan.purge).append(item)
    return plan


# ------------------------------------------------------------------------------------------------- running it
async def run_cleanup(
    session: AsyncSession,
    storage: StorageBackend,
    *,
    dry_run: bool,
    actor: User | None,
    ip: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Apply the plan. A dry run returns it unchanged. Returns the plan's summary plus what was done."""
    plan = await build_plan(session, now)
    out = plan.summary()
    out["dry_run"] = dry_run
    if dry_run:
        return out
    stamp = plan.now
    expire_ids = [uuid.UUID(i.asset_id) for i in plan.expire]
    errors: list[str] = []
    if expire_ids:
        await session.execute(
            update(MediaAsset)
            .where(MediaAsset.id.in_(expire_ids), MediaAsset.deleted_at.is_(None))
            .values(deleted_at=stamp)
        )
        await session.execute(
            update(VideoSource).where(VideoSource.original_asset_id.in_(expire_ids)).values(files_removed_at=stamp)
        )

    purged = 0
    freed = 0
    for item in plan.purge:
        try:
            await asyncio.to_thread(storage.delete, item.storage_key)
        except Exception as exc:  # the row stays so the next run tries again; one bad file must not stop the rest
            log.exception("could not remove %s", item.storage_key)
            errors.append(f"{item.asset_id}: {type(exc).__name__}")
            continue
        asset = await session.get(MediaAsset, uuid.UUID(item.asset_id))
        if asset is not None:
            await session.delete(asset)
        purged += 1
        freed += item.size_bytes
    out.update(expired_now=len(expire_ids), purged_now=purged, freed_bytes=freed, errors=errors)
    summary = {
        "at": stamp.isoformat(),
        "by": str(actor.id) if actor else "schedule",
        "expired": len(expire_ids),
        "purged": purged,
        "freed_bytes": freed,
        "protected": len(plan.protected),
        "errors": len(errors),
    }
    await _put(session, LAST_RUN, summary)
    if expire_ids or purged or errors:  # the deletion audit log: who, when, how many, and exactly which
        audit.record(
            session,
            "retention.run",
            actor_id=actor.id if actor else None,
            actor_kind="user" if actor else "system",
            details={
                **summary,
                "expired_ids": [str(i) for i in expire_ids[:MAX_LISTED]],
                "purged_ids": [i.asset_id for i in plan.purge[:MAX_LISTED]],
            },
            ip=ip,
        )
    await session.commit()
    return out


async def trash(session: AsyncSession) -> list[dict[str, Any]]:
    grace = int((await get_policy(session))["grace_days"])
    rows = (
        await session.execute(
            select(MediaAsset, Project.name)
            .join(Project, Project.id == MediaAsset.project_id)
            .where(MediaAsset.deleted_at.is_not(None))
            .order_by(MediaAsset.deleted_at.desc())
            .limit(MAX_LISTED)
        )
    ).all()
    out = []
    for a, pname in rows:
        assert a.deleted_at is not None
        out.append(
            {
                "asset_id": str(a.id),
                "project_id": str(a.project_id),
                "project": pname,
                "kind": a.kind,
                "size_bytes": a.size_bytes,
                "deleted_at": a.deleted_at.isoformat(),
                "removed_for_good_at": (a.deleted_at + timedelta(days=grace)).isoformat(),
            }
        )
    return out


async def restore(
    session: AsyncSession, storage: StorageBackend, actor: User, asset_ids: list[uuid.UUID], ip: str | None
) -> dict[str, Any]:
    """Bring files back from the trash. Only possible while the file is still there."""
    restored: list[str] = []
    gone: list[str] = []
    for aid in asset_ids:
        a = await session.get(MediaAsset, aid)
        if a is None or a.deleted_at is None:
            continue
        if await asyncio.to_thread(storage.stat, a.storage_key) is None:
            gone.append(str(aid))  # already removed for good (or never there): cannot come back
            continue
        a.deleted_at = None
        await session.execute(
            update(VideoSource).where(VideoSource.original_asset_id == a.id).values(files_removed_at=None)
        )
        restored.append(str(aid))
    audit.record(session, "retention.restore", actor_id=actor.id, details={"restored": restored, "gone": gone}, ip=ip)
    await session.commit()
    return {"restored": restored, "gone": gone}


# ------------------------------------------------------------------------------------------------- usage and quota
async def report(session: AsyncSession) -> dict[str, Any]:
    policy = await get_policy(session)
    by_kind = {
        k: {"files": n, "bytes": int(b)}
        for k, n, b in (
            await session.execute(
                select(MediaAsset.kind, func.count(), func.coalesce(func.sum(MediaAsset.size_bytes), 0))
                .where(MediaAsset.deleted_at.is_(None))
                .group_by(MediaAsset.kind)
            )
        ).all()
    }
    by_project = [
        {"project_id": str(pid), "name": name, "files": n, "bytes": int(b)}
        for pid, name, n, b in (
            await session.execute(
                select(
                    Project.id,
                    Project.name,
                    func.count(MediaAsset.id),
                    func.coalesce(func.sum(MediaAsset.size_bytes), 0),
                )
                .join(MediaAsset, MediaAsset.project_id == Project.id)
                .where(MediaAsset.deleted_at.is_(None))
                .group_by(Project.id, Project.name)
                .order_by(func.sum(MediaAsset.size_bytes).desc())
                .limit(50)
            )
        ).all()
    ]
    t_files, t_bytes = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(MediaAsset.size_bytes), 0)).where(
                MediaAsset.deleted_at.is_not(None)
            )
        )
    ).one()
    live = sum(v["bytes"] for v in by_kind.values())
    used = live + int(t_bytes)  # the trash still occupies the disk
    last = await _setting(session, LAST_RUN)
    return {
        "policy": policy,
        "used_bytes": used,
        "live_bytes": live,
        "trash": {"files": int(t_files), "bytes": int(t_bytes)},
        "quota_bytes": policy["quota_bytes"],
        "quota_level": rl.quota_level(used, policy["quota_bytes"]),
        "by_kind": by_kind,
        "by_project": by_project,
        "labels": rl.LABELS,
        "suggested_days": rl.SUGGESTED_DAYS,
        "last_run": last.value if last else None,
    }


async def check_quota(session: AsyncSession, now: datetime | None = None) -> int:
    """Warn the admins once each time usage reaches 80% or 95% of the limit, and again at the next level."""
    r = await report(session)
    level = int(r["quota_level"])
    row = await _setting(session, QUOTA_STATE)
    before = int(row.value.get("level", 0)) if row else 0
    if level != before:
        await _put(session, QUOTA_STATE, {"level": level, "at": (now or _now()).isoformat()})
    if level > before:
        admins = list(
            (await session.execute(select(User.id).where(User.role == "admin", User.is_active.is_(True)))).scalars()
        )
        pct = round(r["used_bytes"] * 100 / r["quota_bytes"])
        ids = await notifications.emit(
            session,
            admins,
            "storage_warning",
            f"Storage is {pct}% full",
            f"OpenClipper is using {r['used_bytes']:,} of {r['quota_bytes']:,} bytes. "
            "Clean up in Storage, or raise the limit.",
            "/storage",
        )
        await session.commit()
        if ids:
            notifications.schedule_webhook(ids[0])
    else:
        await session.commit()
    return level


# ------------------------------------------------------------------------------------------------- orphans
async def orphans(session: AsyncSession, storage: StorageBackend, now: datetime | None = None) -> rl.Orphans:
    now = now or _now()

    def scan() -> dict[str, float | None]:
        out: dict[str, float | None] = {}
        for k in storage.list_prefix(""):
            st = storage.stat(k)
            out[k] = st.modified if st else None
        return out

    files = await asyncio.to_thread(scan)
    rows = {k: str(i) for k, i in (await session.execute(select(MediaAsset.storage_key, MediaAsset.id))).all()}
    return rl.find_orphans(files, rows, now)


async def sweep_orphans(
    session: AsyncSession, storage: StorageBackend, *, dry_run: bool, actor: User, ip: str | None
) -> dict[str, Any]:
    """Remove files nobody refers to; put rows whose file is gone in the trash so nothing offers a broken file."""
    o = await orphans(session, storage)
    out: dict[str, Any] = {
        "dry_run": dry_run,
        "files_without_row": o.files_without_row[:MAX_LISTED],
        "rows_without_file": o.rows_without_file[:MAX_LISTED],
        "counts": {"files_without_row": len(o.files_without_row), "rows_without_file": len(o.rows_without_file)},
    }
    if dry_run:
        return out
    for k in o.files_without_row:
        await asyncio.to_thread(storage.delete, k)
    if o.rows_without_file:
        await session.execute(
            update(MediaAsset)
            .where(MediaAsset.id.in_([uuid.UUID(i) for i in o.rows_without_file]), MediaAsset.deleted_at.is_(None))
            .values(deleted_at=_now())
        )
    audit.record(session, "retention.orphan_sweep", actor_id=actor.id, details=out["counts"], ip=ip)
    await session.commit()
    return out
