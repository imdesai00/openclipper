"""Automation through the real stack: real Postgres, Redis, Celery workers, ffmpeg and a real HTTP server standing in for
the model. The tick is driven by the test (so timing is under its control); everything it starts is real."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from redis import Redis as SyncRedis
from sqlalchemy import func, select

from app.db.models import AiUsageLog, Clip, Notification, Setting
from app.services import automation
from tests.clip_helpers import ready_source
from tests.fake_llm import FakeLLM
from tests.helpers import API, add_provider, discover, invite_user, make_project, route, set_mode, setup_admin

pytestmark = pytest.mark.integration
LLM_KEY = "llm:heartbeat"


def hl(a: str, b: str, score: int) -> dict[str, Any]:
    return {"start_segment_id": a, "end_segment_id": b, "category": "education", "hook": f"hook {a}", "title": f"title {a}-{b}",
            "explanation": "because", "score": score, "standalone": 70, "confidence": 60}  # fmt: skip


META = {"title": "Why sleep beats diet", "hook": "Sleep matters", "description": "Researchers followed people.",
        "short_description": "Sleep and health", "hashtags": ["sleep"], "tags": ["sleep"], "thumbnail_text": "SLEEP",
        "category": "Health", "audience": "Everyone"}  # fmt: skip


def answer(rec: dict[str, Any]) -> tuple[int, Any, dict[str, str]]:
    """Highlights prompts name segment ids; metadata prompts name thumbnail_text. Answer each the right way."""
    text = json.dumps(rec["body"]["messages"])
    if "start_segment_id" in text:
        return (
            200,
            FakeLLM.chat_body(json.dumps({"candidates": [hl("s0", "s1", 90), hl("s2", "s3", 80), hl("s4", "s4", 30)]})),
            {},
        )
    return 200, FakeLLM.chat_body(json.dumps(META)), {}


@pytest.fixture
async def fake():  # type: ignore[no-untyped-def]
    f = FakeLLM()
    f.responder = answer
    yield f
    f.close()


@pytest.fixture
async def env(live, media_worker, fake):  # type: ignore[no-untyped-def]
    await live.app.state.redis.set(LLM_KEY, "1", ex=600)
    async with httpx.AsyncClient(base_url=live.url, timeout=120) as c:
        admin = await setup_admin(c)
        p = await add_provider(c, admin, base_url=fake.url, name="fake", is_local=True)
        m = (await discover(c, admin, p["id"]))[0]
        await route(c, admin, "highlight", m["id"])
        await route(c, admin, "metadata", m["id"])
        # The test video is 20 s long, so the default 20-90 s highlight length cannot fit inside it.
        hs = await c.put(f"{API}/highlights/settings", headers=admin, json={"min_seconds": 5, "max_seconds": 15})
        assert hs.status_code == 200, hs.text
        pid = await make_project(c, admin)
        yield c, admin, pid, live, fake


def ctx_of(live) -> automation.Ctx:  # type: ignore[no-untyped-def]
    s = live.app.state.settings
    return automation.Ctx(
        live.app.state.sessionmaker, live.app.state.redis, SyncRedis.from_url(s.redis_url), s, datetime.now(UTC)
    )


async def tick(live) -> automation.TickResult:  # type: ignore[no-untyped-def]
    ctx = ctx_of(live)
    try:
        return await automation.tick(ctx)
    finally:
        ctx.sync_redis.close()


async def new_rule(c, h, pid, **kw: Any) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    body = {"name": "Weekly podcast", "enabled": True, "config": {"max_clips": 2}, **kw}
    r = await c.post(f"{API}/projects/{pid}/automation/rules", headers=h, json=body)
    assert r.status_code == 201, r.text
    return dict(r.json())


async def runs(c, h, rule_id: str) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
    return list((await c.get(f"{API}/automation/rules/{rule_id}/runs", headers=h)).json())


async def drive(live, c, h, rule_id: str, want: set[str], timeout: float = 300) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    """Tick until the rule's newest run reaches one of the wanted statuses."""
    end = time.monotonic() + timeout
    while True:
        await tick(live)
        rs = await runs(c, h, rule_id)
        if rs and rs[0]["status"] in want:
            return rs[0]
        assert not rs or rs[0]["status"] == "running", f"ended as {rs[0]['status']}: {rs[0]['reason']}"
        assert time.monotonic() < end, f"run did not finish: {rs[:1]}"
        await asyncio.sleep(0.5)


async def notes(live, kind: str | None = None) -> list[Notification]:  # type: ignore[no-untyped-def]
    async with live.app.state.sessionmaker() as s:
        q = select(Notification).order_by(Notification.created_at)
        if kind:
            q = q.where(Notification.kind == kind)
        return list((await s.execute(q)).scalars())


# ------------------------------------------------------------------------------------------------ the main path
async def test_a_semi_rule_runs_end_to_end_and_stops_at_approval(env, red_blue: Path) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, fake = env
    rule = await new_rule(c, h, pid)
    assert rule["mode"] == "semi" and rule["steps"] == ["transcribe", "highlights", "clips", "metadata", "render"]
    sid = await ready_source(c, h, pid, live, red_blue)  # uploaded after the rule, so the rule picks it up by itself

    run = await drive(live, c, h, rule["id"], {"awaiting_approval"})
    assert run["done"] == rule["steps"] and run["trigger"] == "source_ready" and run["reason"] is None
    assert len(run["clip_ids"]) == 2  # max_clips=2; the third candidate scored 30, and the best two do not overlap

    for cid in run["clip_ids"]:
        clip = (await c.get(f"{API}/clips/{cid}", headers=h)).json()
        final = [r for r in clip["renders"] if r["kind"] == "final"]
        assert final and final[0]["state"] == "done" and final[0]["qc_status"] in ("pass", "warn"), clip["renders"]
        meta = (await c.get(f"{API}/clips/{cid}/metadata", headers=h)).json()["platforms"]
        assert {p for p, m in meta.items() if m.get("title")} == {"generic", "youtube", "instagram"}
    async with live.app.state.sessionmaker() as s:
        tagged = (
            await s.execute(
                select(func.count()).select_from(Clip).where(Clip.automation_run_id == uuid.UUID(run["id"]))
            )
        ).scalar_one()
    assert tagged == 2

    ready = await notes(live, "automation_ready")
    assert len(ready) == 1 and "2 clips ready for your approval" in ready[0].body  # only the rule's owner, once

    # Nothing is published, and a decision is recorded with who and when.
    assert (await c.post(f"{API}/automation/runs/{run['id']}/approve", headers=h, json={"note": "good"})).json()[
        "status"
    ] == "approved"
    again = (await c.post(f"{API}/automation/runs/{run['id']}/approve", headers=h, json={})).status_code
    assert again == 409
    # The same source is never processed twice by the same rule.
    await tick(live)
    assert len(await runs(c, h, rule["id"])) == 1
    r = await c.post(f"{API}/automation/rules/{rule['id']}/runs", headers=h, json={"source_id": sid})
    assert r.status_code == 409 and r.json()["code"] == "already_processed"


async def test_a_disabled_or_manual_rule_never_starts_by_itself(env, red_blue: Path) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, _ = env
    off = await new_rule(c, h, pid, name="off", enabled=False)
    manual = await new_rule(c, h, pid, name="manual", mode="manual")
    sid = await ready_source(c, h, pid, live, red_blue)
    for _ in range(3):
        await tick(live)
    assert await runs(c, h, off["id"]) == [] and await runs(c, h, manual["id"]) == []
    r = await c.post(f"{API}/automation/rules/{manual['id']}/runs", headers=h, json={"source_id": sid})
    assert r.status_code == 201 and r.json()["trigger"] == "manual"
    await drive(live, c, h, manual["id"], {"awaiting_approval"})


async def test_existing_sources_are_skipped_unless_asked_for(env, red_blue: Path) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, _ = env
    sid = await ready_source(c, h, pid, live, red_blue)  # before any rule exists
    rule = await new_rule(c, h, pid)
    await tick(live)
    assert await runs(c, h, rule["id"]) == []
    r = await c.put(f"{API}/automation/rules/{rule['id']}", headers=h, json={"include_existing": True})
    assert r.status_code == 200
    await tick(live)
    assert [x["source_id"] for x in await runs(c, h, rule["id"])] == [sid]


# ------------------------------------------------------------------------------------------------ guardrails
async def test_daily_clip_limit_stops_the_second_run(env, red_blue: Path) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, _ = env
    rule = await new_rule(
        c, h, pid, steps=["highlights", "clips"], limits={"max_clips_per_day": 1}, config={"max_clips": 2}
    )
    await ready_source(c, h, pid, live, red_blue)
    first = await drive(live, c, h, rule["id"], {"awaiting_approval"})
    assert len(first["clip_ids"]) == 1 and any("limit allowed 1 of 2" in n for n in first["notes"])

    await ready_source(c, h, pid, live, red_blue)
    second = await drive(live, c, h, rule["id"], {"halted"})
    assert "daily limit of 1 clips" in second["reason"] and second["clip_ids"] == []
    assert len(await notes(live, "automation_halted")) >= 1


async def test_spend_cap_halts_the_run_between_steps(env, red_blue: Path) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, fake = env
    fake.models = [
        {"id": "pricey", "pricing": {"prompt": "0.1", "completion": "0.4"}}
    ]  # $1 and $4 per call-token: dear
    p = await add_provider(c, h, base_url=fake.url, name="cloud", is_local=False)
    m = (await discover(c, h, p["id"]))[0]
    await set_mode(c, h, "HYBRID")
    await route(c, h, "highlight", m["id"])
    await route(c, h, "metadata", m["id"])
    assert (await c.put(f"{API}/automation/settings", headers=h, json={"max_spend_day": "1.00"})).status_code == 200

    rule = await new_rule(c, h, pid, steps=["highlights", "clips", "metadata"])
    await ready_source(c, h, pid, live, red_blue)
    run = await drive(live, c, h, rule["id"], {"halted"})
    assert run["done"] == ["highlights", "clips"] and run["step"] == "metadata"
    assert "daily AI spend cap is reached" in run["reason"]
    # It stopped BEFORE the second model call: exactly one chat request (the highlight one) reached the model.
    assert len(fake.chats()) == 1
    async with live.app.state.sessionmaker() as s:
        spent = (await s.execute(select(func.sum(AiUsageLog.cost_est)))).scalar_one()
    assert Decimal(spent) > Decimal(1)
    st = (await c.get(f"{API}/automation/settings", headers=h)).json()
    assert Decimal(st["spent_day"]) == Decimal(spent) and st["max_spend_day"] == "1.00"
    assert [n.kind for n in await notes(live, "automation_halted")][:1] == ["automation_halted"]


async def test_an_unpriced_hosted_model_stops_a_capped_run_before_any_call(env, red_blue: Path) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, fake = env
    fake.models = [{"id": "mystery"}]  # hosted, and nobody knows what it costs
    p = await add_provider(c, h, base_url=fake.url, name="cloud", is_local=False)
    m = (await discover(c, h, p["id"]))[0]
    await set_mode(c, h, "HYBRID")
    await route(c, h, "highlight", m["id"])
    await c.put(f"{API}/automation/settings", headers=h, json={"max_spend_month": "50"})
    rule = await new_rule(c, h, pid, steps=["highlights"])
    await ready_source(c, h, pid, live, red_blue)
    run = await drive(live, c, h, rule["id"], {"halted"})
    assert "price is unknown for cloud / mystery" in run["reason"] and fake.chats() == []

    # With no cap the same model is allowed: unknown is only a problem when there is a limit to keep.
    await c.put(f"{API}/automation/settings", headers=h, json={"max_spend_month": None})
    r = await c.post(f"{API}/automation/runs/{run['id']}/retry", headers=h)
    assert r.status_code == 200
    done = await drive(live, c, h, rule["id"], {"completed"})
    assert done["done"] == ["highlights"] and len(fake.chats()) == 1
    assert done["clip_ids"] == [] and await notes(live, "automation_ready") == []  # nothing to approve, so no request


async def test_emergency_pause_halts_running_work_and_blocks_new_runs(env, red_blue: Path) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, _ = env
    rule = await new_rule(c, h, pid)
    await ready_source(c, h, pid, live, red_blue)
    await tick(live)  # starts the run and its first step
    assert (await runs(c, h, rule["id"]))[0]["status"] == "running"

    r = await c.post(f"{API}/automation/pause-all", headers=h, json={"reason": "spending too much"})
    assert r.status_code == 200 and r.json() == {"paused": True, "halted_runs": 1}
    run = (await runs(c, h, rule["id"]))[0]
    assert run["status"] == "halted" and "paused by an admin: spending too much" in run["reason"]
    assert (await c.get(f"{API}/automation/status", headers=h)).json()["paused"] is True

    await ready_source(c, h, pid, live, red_blue)
    res = await tick(live)
    assert res.paused and res.started == 0 and len(await runs(c, h, rule["id"])) == 1
    blocked = await c.post(f"{API}/automation/runs/{run['id']}/retry", headers=h)
    assert blocked.status_code == 409 and blocked.json()["code"] == "automation_paused"

    assert (await c.post(f"{API}/automation/resume", headers=h)).json() == {"paused": False}
    assert (await c.post(f"{API}/automation/runs/{run['id']}/retry", headers=h)).status_code == 200
    await drive(live, c, h, rule["id"], {"awaiting_approval"})


async def test_a_failed_step_fails_the_run_with_the_reason_and_can_be_retried(env, red_blue: Path) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, fake = env
    fake.responder = None
    fake.default = (200, FakeLLM.chat_body("this is not json at all"), {})
    rule = await new_rule(c, h, pid, steps=["highlights", "clips"])
    await ready_source(c, h, pid, live, red_blue)
    run = await drive(live, c, h, rule["id"], {"failed"})
    assert run["reason"] and run["done"] == []
    n = await notes(live, "automation_failed")
    assert n and "Automation failed: Weekly podcast" in n[0].title

    fake.responder = answer
    assert (await c.post(f"{API}/automation/runs/{run['id']}/retry", headers=h)).json()["status"] == "running"
    ok = await drive(live, c, h, rule["id"], {"awaiting_approval"})
    assert ok["done"] == ["highlights", "clips"]


async def test_a_rule_stops_when_the_person_it_acts_for_is_deactivated(env, red_blue: Path) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, _ = env
    ed = await invite_user(c, h, "ed@example.com", "editor")
    uid = (await c.get(f"{API}/auth/me", headers=ed)).json()["id"]
    r = await c.post(f"{API}/projects/{pid}/members", headers=h, json={"email": "ed@example.com", "role": "editor"})
    assert r.status_code == 201, r.text
    rule = await new_rule(c, ed, pid)
    r = await c.patch(f"{API}/users/{uid}", headers=h, json={"is_active": False})
    assert r.status_code == 200, r.text
    await ready_source(c, h, pid, live, red_blue)
    run = await drive(live, c, h, rule["id"], {"halted"})
    assert "no longer has an active account" in run["reason"]


# ------------------------------------------------------------------------------------------------ access
async def test_roles_and_ownership(env) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, _ = env
    viewer = await invite_user(c, h, "v@example.com", "viewer")
    other = await invite_user(c, h, "o@example.com", "editor")
    rule = await new_rule(c, h, pid)
    mine = await c.post(f"{API}/projects/{pid}/automation/rules", headers=viewer, json={"name": "x"})
    assert mine.status_code in (403, 404)
    assert (
        await c.get(f"{API}/automation/rules/{rule['id']}", headers=other)
    ).status_code == 404  # not a member: no leak
    assert (await c.get(f"{API}/projects/{pid}/automation/rules", headers=other)).status_code == 404
    for path, body in (("pause-all", {}), ("resume", None)):
        r = (
            await c.post(f"{API}/automation/{path}", headers=other, json=body)
            if body is not None
            else await c.post(f"{API}/automation/{path}", headers=other)
        )
        assert r.status_code == 403
    assert (await c.get(f"{API}/automation/settings", headers=other)).status_code == 403
    assert (
        await c.put(f"{API}/automation/webhook", headers=other, json={"url": "https://8.8.8.8/x"})
    ).status_code == 403
    assert (
        await c.get(f"{API}/automation/status", headers=other)
    ).status_code == 200  # everyone may see whether it is paused
    assert (await c.get(f"{API}/automation/status")).status_code == 401


async def test_invalid_rules_and_caps_are_refused_with_a_reason(env) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, *_ = env
    url = f"{API}/projects/{pid}/automation/rules"
    for body, word in (({"name": "x", "mode": "auto"}, "fully automatic"), ({"name": "x", "steps": ["publish"]}, "from:"),
                       ({"name": "x", "trigger": {"type": "schedule", "every_minutes": 1}}, "minutes")):  # fmt: skip
        r = await c.post(url, headers=h, json=body)
        assert r.status_code == 400 and r.json()["code"] == "invalid_rule" and word in r.json()["message"], r.text
    for bad in ({"max_spend_day": "-1"}, {"max_spend_month": "lots"}, {"max_active_runs": 0}):
        r = await c.put(f"{API}/automation/settings", headers=h, json=bad)
        assert r.status_code == 400, (bad, r.text)


# ------------------------------------------------------------------------------------------------ notifications + webhook
async def test_notifications_are_private_and_can_be_marked_read(env) -> None:  # type: ignore[no-untyped-def]
    c, h, pid, live, _ = env
    other = await invite_user(c, h, "o@example.com", "editor")
    async with live.app.state.sessionmaker() as s:
        uid = (await c.get(f"{API}/auth/me", headers=h)).json()["id"]
        s.add_all(
            [Notification(user_id=uuid.UUID(uid), kind="automation_ready", title=f"t{i}", body="b") for i in range(3)]
        )
        await s.commit()
    got = (await c.get(f"{API}/notifications", headers=h)).json()
    assert got["unread"] == 3 and len(got["items"]) == 3 and not got["items"][0]["read"]
    assert (await c.get(f"{API}/notifications", headers=other)).json() == {"items": [], "unread": 0}
    nid = got["items"][0]["id"]
    assert (await c.post(f"{API}/notifications/{nid}/read", headers=other)).status_code == 404  # not yours
    assert (await c.post(f"{API}/notifications/{nid}/read", headers=h)).status_code == 204
    assert (await c.get(f"{API}/notifications", headers=h)).json()["unread"] == 2
    assert (await c.post(f"{API}/notifications/read-all", headers=h)).status_code == 204
    assert (await c.get(f"{API}/notifications", headers=h)).json()["unread"] == 0


async def test_the_webhook_url_is_a_secret_and_delivery_is_honest(env) -> None:  # type: ignore[no-untyped-def]
    from app.security.crypto import Vault
    from app.services import notifications as nsvc

    c, h, pid, live, _ = env
    secret_url = "https://8.8.8.8/services/T000/B000/SECRETTOKEN123"
    assert (
        await c.put(f"{API}/automation/webhook", headers=h, json={"url": "http://127.0.0.1:9/x"})
    ).status_code == 400  # private
    assert (await c.put(f"{API}/automation/webhook", headers=h, json={"url": "ftp://8.8.8.8/x"})).status_code == 400
    r = await c.put(f"{API}/automation/webhook", headers=h, json={"url": secret_url})
    assert r.status_code == 200 and r.json()["webhook_configured"] is True
    shown = json.dumps((await c.get(f"{API}/automation/settings", headers=h)).json())
    assert "SECRETTOKEN123" not in shown and r.json()["webhook_mask"] not in (None, secret_url)
    async with live.app.state.sessionmaker() as s:
        stored = json.dumps((await s.execute(select(Setting.value).where(Setting.key == "notify"))).scalar_one())
    assert "SECRETTOKEN123" not in stored and "8.8.8.8" not in stored  # encrypted at rest

    uid = (await c.get(f"{API}/auth/me", headers=h)).json()["id"]
    vault = Vault.from_settings(live.app.state.settings)
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append({"url": str(req.url), "body": json.loads(req.content), "ua": req.headers["user-agent"]})
        return httpx.Response(500 if len(seen) == 2 else 200)

    async def send(kind: str = "automation_failed") -> str:
        async with live.app.state.sessionmaker() as s:
            (nid,) = await nsvc.emit(s, [uuid.UUID(uid)], kind, "Automation failed: R", "The model said no.")
            await s.commit()
            status = await nsvc.deliver_webhook(
                s, vault, live.app.state.settings, nid, transport=httpx.MockTransport(handler)
            )
            n = await s.get(Notification, nid)
            assert n
            return f"{status}|{n.webhook_status}|{n.webhook_error}"

    assert (await send()).startswith("sent|sent|None")
    assert seen[0]["url"] == secret_url and seen[0]["body"]["event"] == "automation_failed"
    assert seen[0]["body"]["text"] == "Automation failed: R: The model said no."
    out = await send()  # the webhook answers 500: recorded as failed, with a reason, and the URL is not in it
    assert out.startswith("failed|failed|The webhook answered HTTP 500") and "SECRETTOKEN123" not in out
    assert nsvc.wants_webhook("automation_halted") and not nsvc.wants_webhook(
        "automation_ready"
    )  # ready stays in the app

    # Test button: needs a webhook; queues a real notification.
    assert (await c.post(f"{API}/automation/webhook/test", headers=h)).status_code == 202
    assert (await c.put(f"{API}/automation/webhook", headers=h, json={"url": ""})).json()["webhook_configured"] is False
    assert (await c.post(f"{API}/automation/webhook/test", headers=h)).status_code == 409
