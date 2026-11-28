"""Retention through the real app, Postgres and local storage, with files that really exist. The point of these tests is what
must NOT happen: nothing is deleted unless switched on, a dry run changes nothing, files in use are never touched, and
anything removed can be brought back until the trash period ends."""

from __future__ import annotations

import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, update

from app.db.models import AuditLog, JobStage, MediaAsset, Notification, ProcessingJob, VideoSource
from app.services.jobs import create_job
from tests.clip_helpers import new_clip, ready_source, render
from tests.helpers import API, invite_user, make_project, setup_admin

pytestmark = pytest.mark.integration
DAY = timedelta(days=1)


@pytest.fixture
async def env(live, media_worker):  # type: ignore[no-untyped-def]
    async with httpx.AsyncClient(base_url=live.url, timeout=120) as c:
        admin = await setup_admin(c)
        pid = await make_project(c, admin)
        yield c, admin, pid, live


async def video(c, h, pid, live, red_blue: Path) -> str:  # type: ignore[no-untyped-def]
    """A ready video with a transcript. The helper's stand-in transcription job is marked finished: a job that is
    still queued would (rightly) make the whole project off limits to retention."""
    sid = await ready_source(c, h, pid, live, red_blue)
    async with live.app.state.sessionmaker() as s:
        await s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.status.in_(("queued", "running")))
            .values(status="succeeded", finished_at=datetime.now(UTC))
        )
        await s.commit()
    return sid


async def age(live, days: float, *, deleted: bool = False) -> None:  # type: ignore[no-untyped-def]
    """Make every asset look `days` old (or, for the trash, deleted `days` ago)."""
    col = MediaAsset.deleted_at if deleted else MediaAsset.created_at
    cond = MediaAsset.deleted_at.is_not(None) if deleted else MediaAsset.id.is_not(None)
    async with live.app.state.sessionmaker() as s:
        await s.execute(update(MediaAsset).where(cond).values({col.key: datetime.now(UTC) - timedelta(days=days)}))
        await s.commit()


async def assets(live) -> list[MediaAsset]:  # type: ignore[no-untyped-def]
    async with live.app.state.sessionmaker() as s:
        return list((await s.execute(select(MediaAsset))).scalars())


def on_disk(live, a: MediaAsset) -> bool:  # type: ignore[no-untyped-def]
    return live.app.state.storage.stat(a.storage_key) is not None


async def cleanup(c, h, *, dry_run: bool) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    r = await c.post(f"{API}/storage/cleanup", headers=h, json={"dry_run": dry_run})
    assert r.status_code == 200, r.text
    return dict(r.json())


async def audits(live, action: str) -> list[AuditLog]:  # type: ignore[no-untyped-def]
    async with live.app.state.sessionmaker() as s:
        return list((await s.execute(select(AuditLog).where(AuditLog.action == action))).scalars())


# ------------------------------------------------------------------------------------------------ off by default, dry run
async def test_retention_is_off_by_default_and_a_dry_run_changes_nothing(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    await video(c, h, pid, live, red_blue)
    rep = (await c.get(f"{API}/storage/report", headers=h)).json()
    assert rep["policy"]["enabled"] is False and rep["policy"]["quota_bytes"] is None  # nothing happens by itself
    assert rep["suggested_days"] == {"temp": 1, "failed_job": 7, "source": 7, "clip": 30, "thumbnail": 30}
    assert (await cleanup(c, h, dry_run=True))["expire"]["files"] == 0  # young files: nothing due

    await age(live, 40)
    before = await assets(live)
    plan = await cleanup(c, h, dry_run=True)
    assert plan["dry_run"] is True and plan["enabled"] is False
    assert plan["expire"]["files"] == len(before) and plan["expire"]["bytes"] == sum(a.size_bytes for a in before)
    kinds = {i["kind"] for i in plan["expire_items"]}
    assert {"original", "proxy"} <= kinds and all(i["why"] for i in plan["expire_items"])  # every item says why
    after = await assets(live)
    assert all(a.deleted_at is None for a in after) and all(on_disk(live, a) for a in after)  # nothing touched
    assert await audits(live, "retention.run") == []  # and a dry run is not a deletion


async def test_the_scheduled_run_does_nothing_while_retention_is_off_and_works_when_on(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    from app.tasks import retention as task

    c, h, pid, live = env
    await video(c, h, pid, live, red_blue)
    await age(live, 40)
    off = await task._run()
    assert off["enabled"] is False
    assert all(a.deleted_at is None for a in await assets(live))
    assert (await c.put(f"{API}/storage/policy", headers=h, json={"enabled": True})).status_code == 200
    on = await task._run()
    assert on["enabled"] is True and on["expired"] > 0
    assert all(a.deleted_at is not None for a in await assets(live))  # hidden, not yet gone


# ------------------------------------------------------------------------------------------------ trash, restore, purge
async def test_expired_files_go_to_the_trash_then_can_be_restored(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    sid = await video(c, h, pid, live, red_blue)
    proxy_url = (await c.get(f"{API}/sources/{sid}", headers=h)).json()["proxy_url"]
    assert (await c.get(proxy_url)).status_code in (200, 206)
    await age(live, 40)
    done = await cleanup(c, h, dry_run=False)
    assert done["expired_now"] > 0 and done["purged_now"] == 0

    trashed = await assets(live)
    assert all(a.deleted_at is not None for a in trashed) and all(
        on_disk(live, a) for a in trashed
    )  # hidden, still on disk
    assert (await c.get(proxy_url)).status_code == 404  # no longer served
    src = (await c.get(f"{API}/sources/{sid}", headers=h)).json()
    assert src["files_removed_at"] and src["status"] == "ready"  # the video remembers; its files are what went
    for path, body in ((f"/sources/{sid}/transcribe", {}), (f"/sources/{sid}/clips", {"start_ms": 1000, "end_ms": 5000}),
                       (f"/sources/{sid}/reprocess", None)):  # fmt: skip
        r = await c.post(f"{API}{path}", headers=h, json=body)
        assert r.status_code == 409 and r.json()["code"] == "files_removed", (path, r.text)

    rows = (await c.get(f"{API}/storage/trash", headers=h)).json()
    assert len(rows) == len(trashed) and all(r["removed_for_good_at"] for r in rows)
    ev = (await audits(live, "retention.run"))[0]
    assert ev.details["expired"] == len(trashed) and len(ev.details["expired_ids"]) == len(
        trashed
    )  # who/what/when is on record

    back = (
        await c.post(f"{API}/storage/trash/restore", headers=h, json={"asset_ids": [r["asset_id"] for r in rows]})
    ).json()
    assert len(back["restored"]) == len(rows) and back["gone"] == []
    assert all(a.deleted_at is None for a in await assets(live))
    assert (await c.get(proxy_url)).status_code in (200, 206)  # served again
    src = (await c.get(f"{API}/sources/{sid}", headers=h)).json()
    assert src["files_removed_at"] is None
    assert (
        await c.post(f"{API}/sources/{sid}/clips", headers=h, json={"start_ms": 1000, "end_ms": 5000})
    ).status_code == 201


async def test_after_the_trash_period_files_and_rows_are_removed_for_good_but_the_video_keeps_its_history(
    env, red_blue
) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    sid = await video(c, h, pid, live, red_blue)
    await age(live, 40)
    await cleanup(c, h, dry_run=False)
    keys = [a.storage_key for a in await assets(live)]
    size = sum(a.size_bytes for a in await assets(live))

    await age(live, 3, deleted=True)  # only 3 days in the trash: still there
    mid = await cleanup(c, h, dry_run=False)
    assert mid["purged_now"] == 0 and all(on_disk(live, a) for a in await assets(live))

    await age(live, 8, deleted=True)  # past the 7-day grace period
    dry = await cleanup(c, h, dry_run=True)
    assert dry["purge"]["files"] == len(keys) and all(
        on_disk(live, a) for a in await assets(live)
    )  # a dry run removes nothing
    real = await cleanup(c, h, dry_run=False)
    assert real["purged_now"] == len(keys) and real["freed_bytes"] == size and real["errors"] == []
    assert await assets(live) == []
    assert not [k for k in keys if live.app.state.storage.stat(k)]  # gone from the disk
    src = (await c.get(f"{API}/sources/{sid}", headers=h)).json()
    assert src["files_removed_at"] and src["title"]  # the row stays
    assert (await c.get(f"{API}/sources/{sid}/transcript", headers=h)).status_code == 200  # and so does the transcript
    gone = (await c.post(f"{API}/storage/trash/restore", headers=h, json={"asset_ids": [str(uuid.uuid4())]})).json()
    assert gone["restored"] == []  # nothing to bring back
    assert (await audits(live, "retention.run"))[-1].details["purged"] == len(keys)


async def test_a_zero_day_trash_period_removes_at_once_when_asked_for(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    await video(c, h, pid, live, red_blue)
    assert (await c.put(f"{API}/storage/policy", headers=h, json={"grace_days": 0})).status_code == 200
    await age(live, 40)
    first = await cleanup(c, h, dry_run=False)  # hides them
    second = await cleanup(c, h, dry_run=False)  # and with no grace period, removes them
    assert first["purged_now"] == 0 and second["purged_now"] == first["expired_now"]


# ------------------------------------------------------------------------------------------------ files in use
async def test_files_in_use_are_never_touched(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    sid = await video(c, h, pid, live, red_blue)
    await age(live, 40)
    async with live.app.state.sessionmaker() as s:
        src = await s.get(VideoSource, uuid.UUID(sid))
        assert src
        job = await create_job(s, src, None, kind="transcribe_source", params={})  # queued: it will read these files
        await s.commit()
        job_id = job.id
        leases = (
            await s.execute(
                select(func.count())
                .select_from(__import__("app.db.models", fromlist=["AssetLease"]).AssetLease)
                .where(__import__("app.db.models", fromlist=["AssetLease"]).AssetLease.job_id == job_id)
            )
        ).scalar_one()
    assert leases >= 2  # original and proxy at least

    plan = await cleanup(c, h, dry_run=True)
    assert plan["expire"]["files"] == 0 and plan["protected"]["files"] == len(await assets(live))
    assert any("job" in i["why"] for i in plan["protected_items"])  # and it says why
    await cleanup(c, h, dry_run=False)
    assert all(a.deleted_at is None for a in await assets(live))  # untouched

    async with live.app.state.sessionmaker() as s:  # the job ends: its lease no longer counts
        await s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == job_id)
            .values(status="succeeded", finished_at=datetime.now(UTC))
        )
        await s.commit()
    assert (await cleanup(c, h, dry_run=True))["expire"]["files"] == len(await assets(live))


async def test_a_lapsed_lease_on_a_dead_job_does_not_pin_a_file_forever(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    from app.db.models import AssetLease

    c, h, pid, live = env
    sid = await video(c, h, pid, live, red_blue)
    await age(live, 40)
    async with live.app.state.sessionmaker() as s:
        src = await s.get(VideoSource, uuid.UUID(sid))
        assert src
        job = await create_job(s, src, None, kind="transcribe_source", params={})
        job.status = "failed"  # crashed
        job.finished_at = datetime.now(UTC) - 2 * DAY
        await s.execute(
            update(AssetLease).where(AssetLease.job_id == job.id).values(expires_at=datetime.now(UTC) - DAY)
        )
        await s.commit()
    assert (await cleanup(c, h, dry_run=True))["protected"]["files"] == 0


# ------------------------------------------------------------------------------------------------ clips, per-project, failed jobs
async def test_clip_files_follow_their_own_lifetime_and_a_projects_override_wins(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    sid = await video(c, h, pid, live, red_blue)
    clip = await new_clip(c, h, sid)
    assert (await render(c, h, clip["id"]))["render"]["state"] == "done"
    async with live.app.state.sessionmaker() as s:
        await s.execute(
            update(ProcessingJob).where(ProcessingJob.status.in_(("queued", "running"))).values(status="succeeded")
        )
        await s.commit()
    await age(live, 10)  # past the 7-day source lifetime, inside the 30-day clip lifetime
    plan = await cleanup(c, h, dry_run=True)
    kinds = {i["kind"] for i in plan["expire_items"]}
    assert "original" in kinds and "clip_render" not in kinds and "thumbnail" not in kinds

    # This project keeps its source files for 90 days and expires clips after 5: the override wins, other kinds follow the global policy.
    r = await c.put(f"{API}/projects/{pid}/retention", headers=h, json={"ttl_days": {"source": 90, "clip": 5}})
    assert r.status_code == 200 and r.json()["overrides"] == {"source": 90, "clip": 5}
    plan = await cleanup(c, h, dry_run=True)
    kinds = {i["kind"] for i in plan["expire_items"]}
    assert "original" not in kinds and "proxy" not in kinds and {"clip_render"} <= kinds
    assert (await c.put(f"{API}/projects/{pid}/retention", headers=h, json={"ttl_days": {"source": None}})).json()[
        "overrides"
    ] == {"clip": 5}


async def test_what_a_failed_job_left_behind_expires_but_never_the_upload_itself(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    sid = await video(c, h, pid, live, red_blue)
    assert (
        await c.put(f"{API}/storage/policy", headers=h, json={"ttl_days": {"source": None, "thumbnail": None}})
    ).status_code == 200
    async with live.app.state.sessionmaker() as s:
        src = await s.get(VideoSource, uuid.UUID(sid))
        assert src and src.proxy_asset_id and src.original_asset_id
        job = await create_job(s, src, None, kind="analyze_source", params={})
        job.status, job.finished_at = "failed", datetime.now(UTC) - 10 * DAY
        stages = (
            (await s.execute(select(JobStage).where(JobStage.job_id == job.id).order_by(JobStage.position)))
            .scalars()
            .all()
        )
        stages[0].output_asset_id = src.proxy_asset_id  # the failed job produced the proxy
        stages[1].output_asset_id = src.original_asset_id  # and (wrongly) points at the upload
        await s.commit()
    plan = await cleanup(c, h, dry_run=True)
    assert [i["kind"] for i in plan["expire_items"]] == [
        "proxy"
    ]  # the proxy is due; the upload is never "failed-job debris"


# ------------------------------------------------------------------------------------------------ orphans, quota, access
async def test_orphan_sweep_removes_old_strays_keeps_young_files_and_hides_rows_with_no_file(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    await video(c, h, pid, live, red_blue)
    storage = live.app.state.storage
    root = Path(storage.root)
    old, young = root / "stray" / "old.bin", root / "stray" / "young.bin"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"x" * 10)
    young.write_bytes(b"y" * 10)
    t = time.time() - 3 * 86400
    os.utime(old, (t, t))
    victim = next(a for a in await assets(live) if a.kind == "waveform")
    (root / victim.storage_key).unlink()  # a row whose file has vanished

    dry = (await c.post(f"{API}/storage/orphans", headers=h, json={"dry_run": True})).json()
    assert dry["files_without_row"] == ["stray/old.bin"]  # the young one may still be being written
    assert dry["rows_without_file"] == [str(victim.id)] and old.exists()
    real = (await c.post(f"{API}/storage/orphans", headers=h, json={"dry_run": False})).json()
    assert real["counts"] == {"files_without_row": 1, "rows_without_file": 1}
    assert not old.exists() and young.exists()
    async with live.app.state.sessionmaker() as s:
        assert (await s.get(MediaAsset, victim.id)).deleted_at is not None  # type: ignore[union-attr]
    assert (await audits(live, "retention.orphan_sweep"))[0].details == {"files_without_row": 1, "rows_without_file": 1}


async def test_quota_warns_the_admins_once_per_level(env, red_blue) -> None:  # type: ignore[no-untyped-def]
    from app.services import retention

    c, h, pid, live = env
    await video(c, h, pid, live, red_blue)
    used = (await c.get(f"{API}/storage/report", headers=h)).json()["used_bytes"]
    assert (await c.get(f"{API}/storage/report", headers=h)).json()["quota_level"] == 0  # no limit set: no warning

    async def check() -> int:
        async with live.app.state.sessionmaker() as s:
            return await retention.check_quota(s)

    async def warnings() -> list[Notification]:
        async with live.app.state.sessionmaker() as s:
            return list((await s.execute(select(Notification).where(Notification.kind == "storage_warning"))).scalars())

    await c.put(f"{API}/storage/policy", headers=h, json={"quota_bytes": used * 100 // 85})  # 85% used
    assert (await c.get(f"{API}/storage/report", headers=h)).json()["quota_level"] == 80
    assert await check() == 80 and len(await warnings()) == 1 and "85%" in (await warnings())[0].title
    assert await check() == 80 and len(await warnings()) == 1  # still 80: no second message
    await c.put(f"{API}/storage/policy", headers=h, json={"quota_bytes": used * 100 // 97})  # 97%
    assert await check() == 95 and len(await warnings()) == 2  # the next level warns again
    await c.put(f"{API}/storage/policy", headers=h, json={"quota_bytes": used * 10})
    assert await check() == 0 and len(await warnings()) == 2  # back below: quiet, and reset
    await c.put(f"{API}/storage/policy", headers=h, json={"quota_bytes": used * 100 // 85})
    assert await check() == 80 and len(await warnings()) == 3  # and it can warn again later


async def test_only_admins_set_policy_and_only_owners_set_a_projects_lifetimes(env) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    editor = await invite_user(c, h, "e@example.com", "editor")
    viewer = await invite_user(c, h, "v@example.com", "viewer")
    for method, path, body in (("GET", "/storage/report", None), ("PUT", "/storage/policy", {"enabled": True}), ("POST", "/storage/cleanup", {"dry_run": False}),
                               ("GET", "/storage/trash", None), ("POST", "/storage/orphans", {"dry_run": False})):  # fmt: skip
        for who in (editor, viewer):
            r = await c.request(method, f"{API}{path}", headers=who, json=body)
            assert r.status_code == 403, (method, path, r.status_code)
        assert (await c.request(method, f"{API}{path}", json=body)).status_code == 401
    assert (
        await c.put(f"{API}/projects/{pid}/retention", headers=editor, json={"ttl_days": {"clip": 3}})
    ).status_code == 404  # not a member
    assert (
        await c.post(f"{API}/projects/{pid}/members", headers=h, json={"email": "e@example.com", "role": "editor"})
    ).status_code == 201
    assert (
        await c.put(f"{API}/projects/{pid}/retention", headers=editor, json={"ttl_days": {"clip": 3}})
    ).status_code == 403  # editor, not owner
    assert (await c.get(f"{API}/projects/{pid}/retention", headers=editor)).status_code == 200  # but may read it


async def test_a_bad_policy_is_refused_with_a_reason(env) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live = env
    for body in ({"ttl_days": {"clip": 0}}, {"ttl_days": {"video": 5}}, {"grace_days": -1}, {"quota_bytes": 0}):
        r = await c.put(f"{API}/storage/policy", headers=h, json=body)
        assert r.status_code == 400 and r.json()["code"] == "invalid_policy", (body, r.text)
    assert (
        await c.put(f"{API}/projects/{pid}/retention", headers=h, json={"ttl_days": {"clip": 0}})
    ).status_code == 400
    assert (
        await c.put(f"{API}/projects/{pid}/retention", headers=h, json={"ttl_days": {"nonsense": 3}})
    ).status_code == 400
