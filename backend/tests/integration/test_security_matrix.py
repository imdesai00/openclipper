"""Every operation the API offers, checked as a set (not by hand, one at a time), so adding an endpoint without deciding who
may call it fails a test. Three questions, answered from the live OpenAPI document:

1. Who can call it without signing in?  Only the listed operations. Everything else is 401.
2. Which need an administrator?  Exactly the listed ones: a normal user gets 403 on each, and on nothing else.
3. Does a signed-in stranger (not a member of the project) reach someone else's data?  Never: 403 or 404 for every operation
   that names a project, video, clip, highlight, rule, run, job or token, using real ids and real request bodies, so a
   validation error cannot hide a missing check. A viewer who IS a member can read but not change anything."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.db.models import HighlightCandidate, HighlightRun, Notification, ProcessingJob
from app.services import transcripts
from tests.clip_helpers import new_clip, ready_source
from tests.helpers import API, invite_user, setup_admin

pytestmark = pytest.mark.integration
METHODS = ("get", "post", "put", "patch", "delete")

# Answered without signing in, on purpose. Anything else must be 401 for a stranger.
PUBLIC = {
    ("GET", "/health/live"), ("GET", "/health/ready"), ("GET", "/setup/status"), ("POST", "/setup/admin"),
    ("POST", "/auth/login"), ("POST", "/auth/accept-invite"), ("POST", "/auth/logout"), ("POST", "/auth/refresh"),
    ("POST", "/live/auth"),  # MediaMTX's callback: refuses anything carrying proxy headers, answers only yes or no
    ("GET", "/media/{asset_id}"),  # the link carries its own signed, expiring token
}  # fmt: skip

# Administrators only: a normal user gets 403 on each of these and on no other operation.
ADMIN = {
    ("DELETE", "/models/{model_id}/price"), ("DELETE", "/providers/{provider_id}"), ("DELETE", "/providers/{provider_id}/credential"),
    ("GET", "/ai/mode"), ("GET", "/ai/routes"), ("GET", "/automation/settings"), ("GET", "/highlights/settings"), ("GET", "/models"),
    ("GET", "/providers"), ("GET", "/providers/presets"), ("GET", "/storage/report"), ("GET", "/storage/trash"), ("GET", "/usage"),
    ("GET", "/users"), ("PATCH", "/models/{model_id}"), ("PATCH", "/providers/{provider_id}"), ("PATCH", "/users/{user_id}"),
    ("POST", "/ai/test-prompt"), ("POST", "/asr/models/{name}/download"), ("POST", "/automation/pause-all"),
    ("POST", "/automation/resume"), ("POST", "/automation/webhook/test"), ("POST", "/providers"),
    ("POST", "/providers/{provider_id}/discover"), ("POST", "/providers/{provider_id}/pull"), ("POST", "/providers/{provider_id}/test"),
    ("POST", "/storage/cleanup"), ("POST", "/storage/orphans"), ("POST", "/storage/trash/restore"), ("POST", "/users/invite"),
    ("PUT", "/ai/mode"), ("PUT", "/ai/routes"), ("PUT", "/asr/settings"), ("PUT", "/automation/settings"), ("PUT", "/automation/webhook"),
    ("PUT", "/highlights/settings"), ("PUT", "/models/{model_id}/price"), ("PUT", "/providers/{provider_id}/credential"),
    ("PUT", "/settings/ingest"), ("PUT", "/storage/policy"),
}  # fmt: skip

# POSTs that only read or compute: a viewer may call them.
READ_ONLY_POSTS = {("POST", "/clips/{clip_id}/preview-style")}

NEEDS_RESOURCE = {"project_id", "source_id", "clip_id", "candidate_id", "run_id", "rule_id", "job_id", "template_id", "token_id",
                  "notification_id", "member_id"}  # fmt: skip


@pytest.fixture
async def world(live, media_worker, red_blue: Path):  # type: ignore[no-untyped-def]
    async with httpx.AsyncClient(base_url=live.url, timeout=60) as c:
        admin = await setup_admin(c)
        stranger = await invite_user(c, admin, "stranger@example.com", "editor")
        viewer = await invite_user(c, admin, "viewer@example.com", "viewer")
        editor2 = await invite_user(c, admin, "two@example.com", "editor")
        pid = (await c.post(f"{API}/projects", headers=admin, json={"name": "Secret"})).json()["id"]
        assert (
            await c.post(
                f"{API}/projects/{pid}/members", headers=admin, json={"email": "viewer@example.com", "role": "viewer"}
            )
        ).status_code == 201
        # editor2 is an editor on the site but only a VIEWER of this project: the project role must limit them too
        assert (
            await c.post(
                f"{API}/projects/{pid}/members", headers=admin, json={"email": "two@example.com", "role": "viewer"}
            )
        ).status_code == 201
        sid = await ready_source(c, admin, pid, live, red_blue)
        clip = await new_clip(c, admin, sid)
        rule = (await c.post(f"{API}/projects/{pid}/automation/rules", headers=admin, json={"name": "r"})).json()
        run = (await c.post(f"{API}/automation/rules/{rule['id']}/runs", headers=admin, json={"source_id": sid})).json()
        token = (await c.post(f"{API}/tokens", headers=admin, json={"name": "t", "scopes": ["read"]})).json()
        builtin = (await c.get(f"{API}/templates", headers=admin)).json()[0]
        mine = await c.post(f"{API}/templates", headers=admin, json={"name": "Mine", "style": builtin["style"]})
        assert mine.status_code == 201, mine.text  # a template someone owns: built-in ones are protected for everybody
        me = (await c.get(f"{API}/auth/me", headers=admin)).json()
        async with live.app.state.sessionmaker() as s:
            t = await transcripts.current(s, uuid.UUID(sid))
            hr = HighlightRun(source_id=uuid.UUID(sid), transcript_id=t.id, params_hash="x", params={}, stats={})  # type: ignore[union-attr]
            s.add(hr)
            await s.flush()
            cand = HighlightCandidate(run_id=hr.id, rank=1, start_seg=1, start_word=0, end_seg=2, end_word=3, start_ms=3800, end_ms=9000,
                                      category="other", hook="h", title="T", explanation="e", llm_score=80, standalone_score=70,
                                      confidence=60, final_score=75.0, score_parts={}, provider_name="p", model_name="m")  # fmt: skip
            s.add(cand)
            note = Notification(user_id=uuid.UUID(me["id"]), kind="x", title="t", body="b")
            s.add(note)
            job_id = (
                await s.execute(select(ProcessingJob.id).where(ProcessingJob.source_id == uuid.UUID(sid)).limit(1))
            ).scalar_one()
            await s.execute(
                update(ProcessingJob)
                .where(ProcessingJob.status.in_(("queued", "running")))
                .values(status="succeeded", finished_at=datetime.now(UTC))
            )
            await s.commit()
            ids = {"project_id": pid, "source_id": sid, "clip_id": clip["id"], "candidate_id": str(cand.id), "rule_id": rule["id"],
                   "job_id": str(job_id), "template_id": mine.json()["id"], "token_id": token["id"], "notification_id": str(note.id),
                   "member_id": me["id"], "highlight_run": str(hr.id), "automation_run": run["id"]}  # fmt: skip
        yield c, {"admin": admin, "stranger": stranger, "viewer": viewer, "editor2": editor2}, ids, live


def operations(live) -> list[tuple[str, str]]:  # type: ignore[no-untyped-def]
    out = []
    for path, ops in live.app.openapi()["paths"].items():
        for m in ops:
            if m in METHODS:
                out.append((m.upper(), path.removeprefix("/api/v1")))
    return sorted(out)


def fill(path: str, ids: dict[str, str]) -> str:
    def sub(m: re.Match[str]) -> str:
        name = m.group(1)
        if name == "run_id":
            return ids["automation_run"] if path.startswith("/automation") else ids["highlight_run"]
        if name == "platform":
            return "youtube"
        if name == "name":
            return "tiny"
        if name == "user_id":
            return ids["member_id"]
        return ids.get(name, str(uuid.uuid4()))

    return API + re.sub(r"\{([^}]+)\}", sub, path)


# Bodies that pass validation, so the request reaches the authorization check. (Every other mutating operation is tried with {}.)
BODIES: dict[tuple[str, str], Any] = {
    ("PATCH", "/projects/{project_id}"): {"name": "hijacked"},
    ("DELETE", "/projects/{project_id}"): {"confirm_name": "Secret"},
    ("POST", "/projects/{project_id}/members"): {"email": "stranger@example.com", "role": "editor"},
    ("PUT", "/projects/{project_id}/retention"): {"ttl_days": {"clip": 3}},
    ("POST", "/projects/{project_id}/sources/link"): {"url": "https://example.com/a.mp4", "attested": True},
    ("POST", "/projects/{project_id}/automation/rules"): {"name": "mine now"},
    ("POST", "/projects/{project_id}/live"): {"kind": "rtmp"},
    ("POST", "/live/{session_id}/cut"): {"last_seconds": 10},
    ("PUT", "/automation/rules/{rule_id}"): {"name": "hijacked"},
    ("POST", "/automation/rules/{rule_id}/runs"): {"source_id": "{source_id}"},
    ("POST", "/sources/{source_id}/clips"): {"start_ms": 0, "end_ms": 2000},
    ("PATCH", "/sources/{source_id}/transcript"): {"base_version": 1, "edits": [{"segment_idx": 0, "text": "hijacked"}]},
    ("POST", "/sources/{source_id}/transcript/restore"): {"version": 1},
    ("POST", "/clips/{clip_id}/versions"): {"base_version": 1, "title": "hijacked"},
    ("PUT", "/clips/{clip_id}/metadata/{platform}"): {"title": "hijacked"},
    ("PATCH", "/highlights/{candidate_id}"): {"status": "accepted"},
    ("POST", "/confirmations"): {"action": "delete_project", "target_id": "{project_id}"},
    ("POST", "/clips/{clip_id}/preview-style"): {"width": 1080, "height": 1920},
}  # fmt: skip


def body_for(op: tuple[str, str], ids: dict[str, str]) -> Any:
    b = BODIES.get(op, {})
    if isinstance(b, dict):
        return {k: ids.get(v[1:-1], v) if isinstance(v, str) and v.startswith("{") else v for k, v in b.items()}
    return b


async def send(c, op, ids, headers=None, **extra):  # type: ignore[no-untyped-def]
    method, path = op
    kw: dict[str, Any] = {"headers": headers} if headers else {}
    if method != "GET":
        kw["json"] = body_for(op, ids)
    return await c.request(method, fill(path, ids), **kw, **extra)


# ------------------------------------------------------------------------------------------------ 1 and 2
async def test_only_the_listed_operations_answer_without_signing_in_and_none_crash(world) -> None:  # type: ignore[no-untyped-def]
    c, users, ids, live = world
    ops = operations(live)
    answered, crashed = set(), []
    for op in ops:
        r = await send(c, op, ids)
        if r.status_code != 401:
            answered.add(op)
        if r.status_code >= 500:
            crashed.append((op, r.status_code))
    assert answered == PUBLIC, (
        f"unexpectedly open: {sorted(answered - PUBLIC)}; no longer open: {sorted(PUBLIC - answered)}"
    )
    assert crashed == []
    assert len(ops) > 120  # the enumeration really saw the API


async def test_exactly_the_listed_operations_need_an_administrator(world) -> None:  # type: ignore[no-untyped-def]
    c, users, ids, live = world
    forbidden = set()
    for op in operations(live):
        if op in PUBLIC:
            continue
        r = await send(c, op, ids, users["stranger"])
        assert r.status_code < 500, (op, r.status_code, r.text[:200])
        if (
            r.status_code == 403
            and r.json().get("code") == "forbidden"
            and not any(f"{{{p}}}" in op[1] for p in NEEDS_RESOURCE)
        ):
            forbidden.add(op)
    assert forbidden == ADMIN, (
        f"new admin-only: {sorted(forbidden - ADMIN)}; no longer admin-only: {sorted(ADMIN - forbidden)}"
    )
    # ...and the administrator is not turned away from any of them for lack of rights
    for op in sorted(ADMIN):
        if op in {
            ("DELETE", "/providers/{provider_id}"),
            ("POST", "/automation/pause-all"),
            ("PUT", "/automation/webhook"),
        }:
            continue  # these change shared state; reaching them is shown by the dedicated tests
        r = await send(c, op, ids, users["admin"])
        assert not (r.status_code == 403 and r.json().get("code") == "forbidden"), op


# ------------------------------------------------------------------------------------------------ 3
async def test_a_signed_in_stranger_reaches_nothing_that_belongs_to_a_project(world) -> None:  # type: ignore[no-untyped-def]
    c, users, ids, live = world
    needs_body: list[tuple[str, str]] = []
    leaked: list[tuple[str, str, int]] = []
    checked = 0
    for op in operations(live):
        method, path = op
        names = set(re.findall(r"\{([^}]+)\}", path))
        if op in PUBLIC or op in ADMIN or not (names & NEEDS_RESOURCE):
            continue
        if method == "POST" and path.startswith("/uploads"):
            continue
        r = await send(c, op, ids, users["stranger"])
        checked += 1
        if r.status_code == 422 and op not in BODIES and method != "GET":
            needs_body.append(op)  # a validation error could be hiding a missing check: give it a real body
        elif r.status_code not in (403, 404):
            leaked.append((method, path, r.status_code))
    assert needs_body == [], f"add a valid body for: {needs_body}"
    assert leaked == [], f"a stranger got through: {leaked}"
    assert checked >= 50  # the sweep really covered the resource operations (57 when written)


async def test_a_member_who_is_a_viewer_can_read_but_changes_nothing(world) -> None:  # type: ignore[no-untyped-def]
    c, users, ids, live = world
    changed: list[tuple[str, str, str, int]] = []
    for who in ("viewer", "editor2"):  # a viewer everywhere, and an editor who is only a viewer of this project
        for op in operations(live):
            method, path = op
            names = set(re.findall(r"\{([^}]+)\}", path))
            if op in PUBLIC or op in ADMIN or not (names & NEEDS_RESOURCE) or method == "GET" or op in READ_ONLY_POSTS:
                continue
            if path.startswith(("/tokens", "/notifications", "/uploads", "/confirmations")):
                continue  # a person's own tokens and notifications are theirs, whatever their role in a project
            if who == "editor2" and path.startswith(("/projects/{project_id}/automation", "/templates")):
                continue  # rules are the person's own work, and templates belong to the site
            r = await send(c, op, ids, users[who])
            if r.status_code not in (403, 404):
                changed.append((who, method, path, r.status_code))
    assert changed == [], f"a viewer was allowed to change something: {changed}"
    # and reading works for them (so the 403s above are about writing, not about being locked out)
    for who in ("viewer", "editor2"):
        assert (await c.get(f"{API}/projects/{ids['project_id']}", headers=users[who])).status_code == 200
        assert (await c.get(f"{API}/clips/{ids['clip_id']}", headers=users[who])).status_code == 200


async def test_the_owners_own_calls_still_work_so_the_checks_above_are_not_vacuous(world) -> None:  # type: ignore[no-untyped-def]
    c, users, ids, live = world
    for path in (f"/projects/{ids['project_id']}", f"/sources/{ids['source_id']}", f"/clips/{ids['clip_id']}",
                 f"/jobs/{ids['job_id']}", f"/automation/rules/{ids['rule_id']}", f"/automation/runs/{ids['automation_run']}"):  # fmt: skip
        assert (await c.get(f"{API}{path}", headers=users["admin"])).status_code == 200, path
