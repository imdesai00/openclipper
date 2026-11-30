"""The automation engine: rules, runs, guardrails, and the tick that moves runs forward (SPEC §6.L, D-072 to D-076).

A run is a row, not a long-lived task. Every step either finishes at once or starts jobs and records their ids in
`run.state`; a periodic tick looks at the jobs and moves on. Nothing is held in memory, so a restart loses nothing, and
every guardrail is checked at the moment it matters, from the database.

The run acts as the person who owns the rule, through the same services the screens use, so their role in the project
limits what it can do and the audit log shows who it acted for."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from redis import Redis as SyncRedis
from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import (
    AiModel,
    AiProvider,
    AutomationRule,
    AutomationRun,
    Clip,
    ClipRender,
    HighlightCandidate,
    JobStage,
    PriceEntry,
    ProcessingJob,
    TaskRoute,
    User,
    VideoSource,
)
from app.errors import AppError, not_found
from app.pipeline.runner import request_cancel
from app.services import audit, automation_settings, clip_metadata, clips, highlights, notifications, transcripts
from app.services import automation_logic as al
from app.services.access import Need, require_project
from app.services.llm import effective_price

log = logging.getLogger("openclipper.automation")

ACTIVE = ("running",)
FINISHED = ("awaiting_approval", "approved", "rejected", "failed", "halted", "cancelled")
RETRYABLE = ("failed", "halted", "cancelled")
TASK_OF = {"highlights": "highlight", "metadata": "metadata"}  # step -> the model task it uses
LABEL = {
    "transcribe": "Transcribing",
    "highlights": "Finding highlights",
    "clips": "Making clips",
    "metadata": "Writing titles and descriptions",
    "render": "Rendering",
}


def _now() -> datetime:
    return datetime.now(UTC)


# ------------------------------------------------------------------------------------------------- rules
def rule_out(r: AutomationRule) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "project_id": str(r.project_id),
        "name": r.name,
        "enabled": r.enabled,
        "mode": r.mode,
        "trigger": r.trigger,
        "steps": r.steps,
        "config": r.config,
        "limits": r.limits,
        "include_existing": r.include_existing,
        "last_fired_at": r.last_fired_at.isoformat() if r.last_fired_at else None,
        "created_at": r.created_at.isoformat(),
    }


async def _rule(session: AsyncSession, user: User, rule_id: uuid.UUID, need: Need) -> AutomationRule:
    rule = await session.get(AutomationRule, rule_id)
    if rule is None:
        raise not_found("Rule")
    await require_project(session, user, rule.project_id, need)
    return rule


async def create_rule(
    session: AsyncSession, user: User, project_id: uuid.UUID, body: dict[str, Any], ip: str | None
) -> AutomationRule:
    await require_project(session, user, project_id, Need.WRITE)
    try:
        v = al.validate_rule(body)
    except al.RuleError as exc:
        raise AppError("invalid_rule", str(exc), 400) from exc
    rule = AutomationRule(project_id=project_id, created_by=user.id, **v)
    session.add(rule)
    await session.flush()
    audit.record(
        session, "automation.rule_created", actor_id=user.id, target_type="rule", target_id=str(rule.id), ip=ip
    )
    await session.commit()
    await session.refresh(rule)
    return rule


async def list_rules(session: AsyncSession, user: User, project_id: uuid.UUID) -> list[AutomationRule]:
    await require_project(session, user, project_id, Need.READ)
    q = select(AutomationRule).where(AutomationRule.project_id == project_id).order_by(AutomationRule.created_at)
    return list((await session.execute(q)).scalars())


async def get_rule(session: AsyncSession, user: User, rule_id: uuid.UUID) -> AutomationRule:
    return await _rule(session, user, rule_id, Need.READ)


async def update_rule(
    session: AsyncSession, user: User, rule_id: uuid.UUID, body: dict[str, Any], ip: str | None
) -> AutomationRule:
    rule = await _rule(session, user, rule_id, Need.WRITE)
    merged = {**rule_out(rule), **body}  # a partial update keeps everything it did not mention
    try:
        v = al.validate_rule(merged)
    except al.RuleError as exc:
        raise AppError("invalid_rule", str(exc), 400) from exc
    for k, val in v.items():
        setattr(rule, k, val)
    if body.get("enabled") is True and rule.enabled:
        rule.created_by = user.id  # whoever switches it on is the one it acts for, and answers for
    audit.record(
        session, "automation.rule_updated", actor_id=user.id, target_type="rule", target_id=str(rule.id), ip=ip
    )
    await session.commit()
    await session.refresh(rule)
    return rule


async def delete_rule(session: AsyncSession, user: User, rule_id: uuid.UUID, ip: str | None) -> None:
    rule = await _rule(session, user, rule_id, Need.WRITE)
    audit.record(
        session, "automation.rule_deleted", actor_id=user.id, target_type="rule", target_id=str(rule.id), ip=ip
    )
    await session.delete(rule)
    await session.commit()


# ------------------------------------------------------------------------------------------------- runs
def run_out(run: AutomationRun, rule_name: str | None = None, source_title: str | None = None) -> dict[str, Any]:
    st = run.state or {}
    return {
        "id": str(run.id),
        "rule_id": str(run.rule_id),
        "rule_name": rule_name,
        "project_id": str(run.project_id),
        "source_id": str(run.source_id),
        "source_title": source_title,
        "trigger": run.trigger_kind,
        "status": run.status,
        "step": run.step,
        "step_label": LABEL.get(run.step or ""),
        "done": st.get("done", []),
        "clip_ids": st.get("clip_ids", []),
        "notes": st.get("notes", []),
        "reason": run.reason,
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "decided_at": run.decided_at.isoformat() if run.decided_at else None,
        "decision_note": run.decision_note,
    }


async def list_runs(session: AsyncSession, user: User, rule_id: uuid.UUID, limit: int = 50) -> list[dict[str, Any]]:
    rule = await _rule(session, user, rule_id, Need.READ)
    rows = (
        await session.execute(
            select(AutomationRun, VideoSource.title)
            .join(VideoSource, VideoSource.id == AutomationRun.source_id)
            .where(AutomationRun.rule_id == rule.id)
            .order_by(AutomationRun.started_at.desc())
            .limit(limit)
        )
    ).all()
    return [run_out(r, rule.name, t) for r, t in rows]


async def _run(session: AsyncSession, user: User, run_id: uuid.UUID, need: Need) -> AutomationRun:
    run = await session.get(AutomationRun, run_id)
    if run is None:
        raise not_found("Run")
    await require_project(session, user, run.project_id, need)
    return run


async def get_run(session: AsyncSession, user: User, run_id: uuid.UUID) -> dict[str, Any]:
    run = await _run(session, user, run_id, Need.READ)
    rule = await session.get(AutomationRule, run.rule_id)
    src = await session.get(VideoSource, run.source_id)
    return run_out(run, rule.name if rule else None, src.title if src else None)


async def start_run(
    session: AsyncSession, user: User, rule_id: uuid.UUID, source_id: uuid.UUID, ip: str | None
) -> AutomationRun:
    """Run a rule on one source now (the only way a manual rule runs). A source is processed once per rule."""
    rule = await _rule(session, user, rule_id, Need.WRITE)
    src = await session.get(VideoSource, source_id)
    if src is None or src.project_id != rule.project_id:
        raise not_found("Source")
    if src.status != "ready":
        raise AppError("source_not_ready", "Wait until this video has finished processing.", 409)
    if (await automation_settings.get(session))["paused"]:
        raise AppError("automation_paused", "Automation is paused by an admin.", 409)
    existing = (
        await session.execute(
            select(AutomationRun).where(AutomationRun.rule_id == rule.id, AutomationRun.source_id == source_id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise AppError(
            "already_processed",
            "This rule has already processed this video. Use Retry on that run to run it again.",
            409,
        )
    run = AutomationRun(
        rule_id=rule.id, project_id=rule.project_id, source_id=source_id, trigger_kind="manual", state={"done": []}
    )
    session.add(run)
    audit.record(
        session, "automation.run_started", actor_id=user.id, target_type="source", target_id=str(source_id), ip=ip
    )
    await session.commit()
    await session.refresh(run)
    return run


async def _cancel_jobs(session: AsyncSession, sync_redis: SyncRedis, job_ids: list[str]) -> None:
    for jid in job_ids:
        job = await session.get(ProcessingJob, uuid.UUID(jid))
        if job is None or job.status not in ("queued", "running"):
            continue
        request_cancel(sync_redis, job.id)  # a running ffmpeg notices within about a second
        if job.status == "queued":
            job.status, job.finished_at = "cancelled", _now()
            await session.execute(
                update(JobStage)
                .where(JobStage.job_id == job.id, JobStage.status == "pending")
                .values(status="cancelled")
            )


def _finish(run: AutomationRun, status: str, reason: str | None = None) -> None:
    run.status, run.reason, run.finished_at = status, reason, _now()


async def cancel_run(
    session: AsyncSession, sync_redis: SyncRedis, user: User, run_id: uuid.UUID, ip: str | None
) -> None:
    run = await _run(session, user, run_id, Need.WRITE)
    if run.status != "running":
        raise AppError("not_cancellable", "Only a run that is in progress can be cancelled.", 409)
    await _cancel_jobs(session, sync_redis, list((run.state or {}).get("jobs", [])))
    _finish(run, "cancelled", f"Cancelled by {user.display_name}.")
    audit.record(session, "automation.run_cancelled", actor_id=user.id, target_type="run", target_id=str(run.id), ip=ip)
    await session.commit()


async def retry_run(session: AsyncSession, user: User, run_id: uuid.UUID, ip: str | None) -> AutomationRun:
    """Run again from the step that stopped it. Steps already done are kept (and their results reused)."""
    run = await _run(session, user, run_id, Need.WRITE)
    if run.status not in RETRYABLE:
        raise AppError("not_retryable", "Only a failed, halted or cancelled run can be retried.", 409)
    if (await automation_settings.get(session))["paused"]:
        raise AppError("automation_paused", "Automation is paused by an admin.", 409)
    st = dict(run.state or {})
    st.update(jobs=[], renders=[], current=None)
    run.state, run.status, run.reason, run.finished_at = st, "running", None, None
    audit.record(session, "automation.run_retried", actor_id=user.id, target_type="run", target_id=str(run.id), ip=ip)
    await session.commit()
    await session.refresh(run)
    return run


async def decide_run(
    session: AsyncSession, user: User, run_id: uuid.UUID, approve: bool, note: str | None, ip: str | None
) -> AutomationRun:
    """The approval gate of a semi-automatic rule. It records who decided and when; nothing is published (D-072)."""
    run = await _run(session, user, run_id, Need.WRITE)
    if run.status != "awaiting_approval":
        raise AppError("not_awaiting_approval", "This run is not waiting for a decision.", 409)
    run.status = "approved" if approve else "rejected"
    run.decided_by, run.decided_at = user.id, _now()
    run.decision_note = (note or "").strip()[:500] or None
    audit.record(
        session,
        "automation.run_approved" if approve else "automation.run_rejected",
        actor_id=user.id,
        target_type="run",
        target_id=str(run.id),
        ip=ip,
    )
    await session.commit()
    await session.refresh(run)
    return run


# ------------------------------------------------------------------------------------------------- engine
@dataclass
class Ctx:
    sm: async_sessionmaker[AsyncSession]
    redis: Redis
    sync_redis: SyncRedis
    settings: Settings
    now: datetime


class Stop(Exception):
    """A run cannot go on. `status` is failed (something broke) or halted (a guardrail or a person said stop)."""

    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status, self.reason = status, reason


def _state(run: AutomationRun, **kw: Any) -> dict[str, Any]:
    run.state = {**(run.state or {}), **kw}  # a new dict, or SQLAlchemy does not see the change
    return run.state


async def _recipients(session: AsyncSession, rule: AutomationRule) -> list[uuid.UUID]:
    admins = (await session.execute(select(User.id).where(User.role == "admin", User.is_active.is_(True)))).scalars()
    return ([rule.created_by] if rule.created_by else []) + list(admins)


async def _notify(
    session: AsyncSession, rule: AutomationRule, kind: str, title: str, body: str, link: str
) -> uuid.UUID | None:
    """Add the notifications (caller commits, then calls `_send`). Returns the id that carries the webhook."""
    who = await _recipients(session, rule) if kind != "automation_ready" else [u for u in [rule.created_by] if u]
    ids = await notifications.emit(session, who, kind, title, body, link)
    return ids[0] if ids else None


def _send(kind: str, nid: uuid.UUID | None) -> None:
    if nid is not None and notifications.wants_webhook(kind):
        try:
            notifications.schedule_webhook(nid)
        except Exception:  # the broker being down must not undo a state change that already happened
            log.exception("could not queue the webhook for notification %s", nid)


async def _owner(session: AsyncSession, rule: AutomationRule) -> User:
    user = await session.get(User, rule.created_by) if rule.created_by else None
    if user is None or not user.is_active:
        raise Stop("halted", "The person this rule acts for no longer has an active account. Switch the rule on again.")
    if user.role == "viewer":
        raise Stop("halted", "The person this rule acts for is now a viewer and cannot edit. Switch the rule on again.")
    return user


async def _spend_gate(session: AsyncSession, step: str, now: datetime) -> None:
    """The hard stop (D-076): checked before a step that can call a model starts."""
    cfg = await automation_settings.get(session)
    max_day, max_month = al.money(cfg["max_spend_day"]), al.money(cfg["max_spend_month"])
    if max_day is None and max_month is None:
        return
    unpriced: str | None = None
    task = TASK_OF[step]
    models = (
        await session.execute(
            select(AiModel, AiProvider, PriceEntry)
            .join(TaskRoute, TaskRoute.model_id == AiModel.id)
            .join(AiProvider, AiProvider.id == AiModel.provider_id)
            .outerjoin(PriceEntry, PriceEntry.model_id == AiModel.id)
            .where(TaskRoute.task == task)
        )
    ).all()
    for model, provider, price in models:  # every model in the fallback chain: any of them may be the one that answers
        if effective_price(model, price, provider) is None:
            unpriced = f"{provider.name} / {model.model_id}"
            break
    day, month, calls = await automation_settings.spend(session, now, unpriced_since_month=max_month is not None)
    v = al.spend_verdict(
        day_total=day,
        month_total=month,
        max_day=max_day,
        max_month=max_month,
        unpriced_calls=calls,
        unpriced_model=unpriced,
    )
    if not v.ok:
        raise Stop("halted", v.reason)


async def _jobs_state(session: AsyncSession, job_ids: list[str], step: str) -> bool:
    """True when every job finished well, False while any is still going. Raises Stop when one failed."""
    done = True
    for jid in job_ids:
        job = await session.get(ProcessingJob, uuid.UUID(jid))
        if job is None:
            raise Stop("failed", f"{LABEL[step]} stopped: its job disappeared.")
        if job.status == "failed":
            raise Stop(
                "failed", f"{LABEL[step]} failed: {job.error_message or job.error_code or 'no reason was recorded'}"
            )
        if job.status == "cancelled":
            raise Stop("halted", f"{LABEL[step]} was cancelled.")
        if job.status != "succeeded":
            done = False
    return done


async def _begin(
    ctx: Ctx, session: AsyncSession, run: AutomationRun, rule: AutomationRule, user: User, step: str
) -> bool:
    """Start a step. True = it needs no waiting, False = jobs were started and are recorded in the state."""
    cfg = rule.config
    if step in TASK_OF:
        await _spend_gate(session, step, ctx.now)

    if step == "transcribe":
        if await transcripts.current(session, run.source_id) is not None:
            return True  # never re-run recognition over a transcript that exists: it may hold someone's edits
        r = await transcripts.request_transcription(
            session, ctx.redis, ctx.settings, user, run.source_id, language=None, model=None, force=False, ip=None
        )
        if r.reused or r.job is None:
            return True
        _state(run, jobs=[str(r.job.id)])
        return False

    if step == "highlights":
        h = await highlights.request_run(session, ctx.redis, user, run.source_id, {}, None)
        if h.reused or h.job is None:
            return True
        _state(run, jobs=[str(h.job.id)])
        return False

    if step == "clips":
        await _make_clips(ctx, session, run, rule, user)
        return True

    clip_ids = [uuid.UUID(c) for c in (run.state or {}).get("clip_ids", [])]
    if step == "metadata":
        jobs = []
        for cid in clip_ids:
            job = await clip_metadata.request_generation(
                session, ctx.redis, user, cid, list(cfg["platforms"]), False, None
            )
            jobs.append(str(job.id))
        _state(run, jobs=jobs)
        return not jobs

    if step == "render":
        jobs, renders = [], []
        for cid in clip_ids:
            rr = await clips.request_render(
                session, user, ctx.settings, cid, version=None, kind="final", force=False, ip=None
            )
            renders.append(str(rr.render.id))
            if rr.job is not None:
                jobs.append(str(rr.job.id))
        _state(run, jobs=jobs, renders=renders)
        return not jobs
    raise Stop("failed", f"Unknown step {step}.")  # unreachable: validate_rule only allows known steps


async def _make_clips(ctx: Ctx, session: AsyncSession, run: AutomationRun, rule: AutomationRule, user: User) -> None:
    latest = await highlights.latest_run(session, run.source_id)
    if latest is None:
        raise Stop("failed", "There are no highlights to make clips from.")
    rows = (
        await session.execute(
            select(HighlightCandidate).where(
                HighlightCandidate.run_id == latest[0].id, HighlightCandidate.status != "rejected"
            )
        )
    ).scalars()
    cands = [al.Candidate(str(c.id), c.start_ms, c.end_ms, c.final_score) for c in rows]
    picked = al.select_candidates(cands, int(rule.config["max_clips"]), int(rule.config["min_score"]))
    if not picked:
        best = max((c.score for c in cands), default=None)
        why = (
            "no highlights were found"
            if best is None
            else f"the best highlight scored {best:.0f}, under your minimum of {rule.config['min_score']}"
        )
        raise Stop("failed", f"No clips were made: {why}.")
    made_today = (
        await session.execute(
            select(func.count())
            .select_from(Clip)
            .join(AutomationRun, AutomationRun.id == Clip.automation_run_id)
            .where(AutomationRun.rule_id == rule.id, Clip.created_at >= al.day_start(ctx.now))
        )
    ).scalar_one()
    limit = rule.limits.get("max_clips_per_day")
    n = al.clips_allowed(limit, int(made_today), len(picked))
    if n == 0:
        raise Stop("halted", f"The daily limit of {limit} clips for this rule is reached ({made_today} made today).")
    ids: list[str] = []
    for cand in picked[:n]:
        clip, created = await clips.create_from_highlight(session, user, uuid.UUID(cand.id), None)
        if created:
            clip.automation_run_id = run.id  # only clips this run made count toward the daily limit
        ids.append(str(clip.id))
    notes = list((run.state or {}).get("notes", []))
    if n < len(picked):
        notes.append(f"The daily limit allowed {n} of {len(picked)} clips.")
    _state(run, clip_ids=ids, notes=notes)


async def _summary(session: AsyncSession, run: AutomationRun) -> str:
    st = run.state or {}
    ids = [uuid.UUID(c) for c in st.get("clip_ids", [])]
    n = len(ids)
    text = f"{n} clip{'s' if n != 1 else ''} ready for your approval."
    if "render" in st.get("done", []) and ids:
        from app.db.models import ClipVersion

        failed = (
            await session.execute(
                select(func.count(func.distinct(ClipVersion.clip_id)))
                .select_from(ClipRender)
                .join(ClipVersion, ClipVersion.id == ClipRender.clip_version_id)
                .where(ClipVersion.clip_id.in_(ids), ClipRender.kind == "final", ClipRender.qc_status == "fail")
            )
        ).scalar_one()
        if failed:
            text += f" {failed} failed the quality checks; look at them first."
    return text


async def advance(ctx: Ctx, run_id: uuid.UUID) -> None:
    """Move one run as far as it can go right now. Never raises: a problem becomes the run's visible status."""
    async with ctx.sm() as session:
        run = await session.get(AutomationRun, run_id, with_for_update=True)
        if run is None or run.status != "running":
            return
        rule = await session.get(AutomationRule, run.rule_id)
        if rule is None:
            return
        rule_id = rule.id  # read now: a rollback expires every loaded object, and expired ones cannot be read here
        at_step: str | None = run.step
        try:
            try:
                user = await _owner(session, rule)
                for _ in range(len(al.STEPS) + 1):  # steps that need no waiting chain on in the same tick
                    st = run.state or {}
                    done = list(st.get("done", []))
                    step = al.next_step(list(rule.steps), done)
                    if step is None:
                        _state(run, current=None)
                        run.step = None
                        if not st.get("clip_ids"):
                            _finish(run, "completed")  # nothing was made, so there is nothing to approve
                            await session.commit()
                            return
                        _finish(run, "awaiting_approval")
                        nid = await _notify(
                            session, rule, "automation_ready", f"Ready for approval: {rule.name}",
                            await _summary(session, run), f"/projects/{run.project_id}",
                        )  # fmt: skip
                        await session.commit()
                        _send("automation_ready", nid)
                        return
                    run.step = at_step = step
                    if st.get("current") != step:
                        finished = await _begin(ctx, session, run, rule, user, step)
                        _state(run, current=step)
                        if not finished:
                            await session.commit()
                            return
                    elif not await _jobs_state(session, list(st.get("jobs", [])), step):
                        return  # still working: look again next tick
                    _state(run, done=[*done, step], current=None, jobs=[], renders=[])
                    await session.commit()
            except AppError as exc:
                raise Stop("failed", f"{LABEL.get(run.step or '', 'A step')} could not start: {exc.message}") from exc
        except Stop as stop:
            await session.rollback()  # expires every loaded object: fetch them again before touching them
            run = await session.get(AutomationRun, run_id, with_for_update=True)
            rule = await session.get(AutomationRule, rule_id)
            assert run is not None and rule is not None
            await _cancel_jobs(session, ctx.sync_redis, list((run.state or {}).get("jobs", [])))
            run.step = at_step  # the rollback undid it: say which step this stopped at
            _finish(run, stop.status, stop.reason)
            kind = "automation_failed" if stop.status == "failed" else "automation_halted"
            word = "failed" if stop.status == "failed" else "was stopped"
            nid = await _notify(
                session, rule, kind, f"Automation {word}: {rule.name}", stop.reason, f"/projects/{run.project_id}"
            )
            await session.commit()
            _send(kind, nid)
        except Exception as exc:  # a bug must be visible on the run, not lost in a worker log
            log.exception("automation run %s crashed", run_id)
            await session.rollback()
            run = await session.get(AutomationRun, run_id, with_for_update=True)
            rule = await session.get(AutomationRule, rule_id)
            assert run is not None and rule is not None
            run.step = at_step
            _finish(
                run,
                "failed",
                f"Something went wrong inside OpenClipper ({type(exc).__name__}). It is in the server log.",
            )
            nid = await _notify(
                session,
                rule,
                "automation_failed",
                f"Automation failed: {rule.name}",
                run.reason or "",
                f"/projects/{run.project_id}",
            )
            await session.commit()
            _send("automation_failed", nid)


async def halt_running(ctx: Ctx, reason: str) -> int:
    """Emergency stop: every run in progress is halted and its current jobs are cancelled. Returns how many."""
    n = 0
    async with ctx.sm() as session:
        runs = (
            (await session.execute(select(AutomationRun).where(AutomationRun.status == "running").with_for_update()))
            .scalars()
            .all()
        )
        for run in runs:
            await _cancel_jobs(session, ctx.sync_redis, list((run.state or {}).get("jobs", [])))
            _finish(run, "halted", reason)
            n += 1
        if runs:
            rules = {
                r.id: r
                for r in (
                    await session.execute(
                        select(AutomationRule).where(AutomationRule.id.in_({x.rule_id for x in runs}))
                    )
                ).scalars()
            }
            sent: list[uuid.UUID] = []
            for run in runs:
                if (rule := rules.get(run.rule_id)) is not None:
                    nid = await _notify(
                        session,
                        rule,
                        "automation_halted",
                        f"Automation was stopped: {rule.name}",
                        reason,
                        f"/projects/{run.project_id}",
                    )
                    if nid:
                        sent.append(nid)
            await session.commit()
            for nid in sent:
                _send("automation_halted", nid)
    return n


async def _start_new_runs(ctx: Ctx, capacity: int) -> int:
    """Look for sources that enabled rules have not processed yet and start runs for them, up to `capacity`."""
    started = 0
    async with ctx.sm() as session:
        rules = (
            (
                await session.execute(
                    select(AutomationRule).where(AutomationRule.enabled.is_(True), AutomationRule.mode == "semi")
                )
            )
            .scalars()
            .all()
        )
        for rule in rules:
            if capacity - started <= 0:
                break
            if rule.trigger.get("type") == "schedule":
                if not al.schedule_due(int(rule.trigger["every_minutes"]), rule.last_fired_at, ctx.now):
                    continue
                rule.last_fired_at = ctx.now
            q = (
                select(VideoSource)
                .where(
                    VideoSource.project_id == rule.project_id,
                    VideoSource.status == "ready",
                    ~select(AutomationRun.id)
                    .where(AutomationRun.rule_id == rule.id, AutomationRun.source_id == VideoSource.id)
                    .exists(),
                )
                .order_by(VideoSource.created_at)
                .limit(capacity - started)
            )
            if not rule.include_existing:
                q = q.where(VideoSource.created_at >= rule.created_at)
            for src in (await session.execute(q)).scalars():
                session.add(
                    AutomationRun(
                        rule_id=rule.id,
                        project_id=rule.project_id,
                        source_id=src.id,
                        trigger_kind=rule.trigger["type"],
                        state={"done": []},
                    )
                )
                started += 1
            await session.commit()
    return started


@dataclass
class TickResult:
    paused: bool = False
    halted: int = 0
    started: int = 0
    advanced: int = 0


async def tick(ctx: Ctx) -> TickResult:
    """One pass: honour the emergency pause, start runs for new sources, move every run in progress."""
    res = TickResult()
    async with ctx.sm() as session:
        cfg = await automation_settings.get(session)
    if cfg["paused"]:
        res.paused = True
        why = cfg.get("pause_reason")
        res.halted = await halt_running(ctx, "Automation is paused by an admin" + (f": {why}" if why else "."))
        return res
    async with ctx.sm() as session:
        active = (
            await session.execute(
                select(func.count()).select_from(AutomationRun).where(AutomationRun.status == "running")
            )
        ).scalar_one()
    res.started = await _start_new_runs(ctx, max(0, int(cfg["max_active_runs"]) - int(active)))
    async with ctx.sm() as session:
        ids = list(
            (
                await session.execute(
                    select(AutomationRun.id).where(AutomationRun.status == "running").order_by(AutomationRun.started_at)
                )
            ).scalars()
        )
    for rid in ids:
        await advance(ctx, rid)
        res.advanced += 1
    return res
