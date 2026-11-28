"""API tokens through the real app, Postgres and Redis: what a token may reach, how it is limited, what is recorded, and the
two-step confirmation that stops a token deleting a project in one call."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.db.models import ApiToken, AuditLog, Project
from tests.helpers import API, invite_user, make_project, setup_admin

pytestmark = pytest.mark.integration


@pytest.fixture
async def env(live):  # type: ignore[no-untyped-def]
    async with httpx.AsyncClient(base_url=live.url, timeout=60) as c:
        admin = await setup_admin(c)
        yield c, admin, live


async def mint(c, h, scopes=("read", "write", "delete"), name="Claude Desktop", **kw: Any) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    r = await c.post(f"{API}/tokens", headers=h, json={"name": name, "scopes": list(scopes), **kw})
    assert r.status_code == 201, r.text
    return dict(r.json())


def bearer(t: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {t['token']}"}


async def test_a_token_is_shown_once_stored_only_as_a_hash_and_works(env) -> None:  # type: ignore[no-untyped-def]
    c, h, live = env
    t = await mint(c, h)
    assert (
        t["token"].startswith("ocp_") and t["prefix"] == t["token"][:10] and t["scopes"] == ["read", "write", "delete"]
    )
    listed = (await c.get(f"{API}/tokens", headers=h)).json()
    assert [x["id"] for x in listed] == [t["id"]] and "token" not in listed[0]  # never shown again
    async with live.app.state.sessionmaker() as s:
        row = (await s.execute(select(ApiToken))).scalar_one()
        assert t["token"] not in (row.token_hash, row.prefix, row.name) and len(row.token_hash) == 64
    pid = await make_project(c, h, "Mine")
    r = await c.get(f"{API}/projects", headers=bearer(t))
    assert r.status_code == 200 and pid in str(r.json())
    created = await c.post(f"{API}/projects", headers=bearer(t), json={"name": "From a token"})
    assert created.status_code == 201


async def test_scopes_limit_what_a_token_can_do(env) -> None:  # type: ignore[no-untyped-def]
    c, h, _ = env
    pid = await make_project(c, h)
    ro = bearer(await mint(c, h, scopes=("read",)))
    assert (await c.get(f"{API}/projects/{pid}", headers=ro)).status_code == 200
    r = await c.post(f"{API}/projects", headers=ro, json={"name": "x"})
    assert (
        r.status_code == 403 and r.json()["code"] == "insufficient_scope" and r.json()["details"]["needed"] == "write"
    )
    rw = bearer(await mint(c, h, scopes=("read", "write"), name="rw"))
    assert (await c.post(f"{API}/projects", headers=rw, json={"name": "ok"})).status_code == 201
    r = await c.request("DELETE", f"{API}/projects/{pid}", headers=rw, json={"confirm_name": "Podcast"})
    assert r.status_code == 403 and r.json()["details"]["needed"] == "delete"
    # a scope is not implied by another: a write-only token cannot even read
    wo = bearer(await mint(c, h, scopes=("write",), name="wo"))
    assert (await c.get(f"{API}/projects", headers=wo)).json()["code"] == "insufficient_scope"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/auth/me"), ("GET", "/users"), ("GET", "/tokens"), ("POST", "/tokens"), ("GET", "/providers"),
        ("GET", "/automation/settings"), ("POST", "/automation/pause-all"), ("PUT", "/automation/webhook"),
        ("GET", "/highlights/settings"), ("POST", "/uploads"), ("GET", "/features"), ("GET", "/models"),
    ],
)  # fmt: skip
async def test_tokens_cannot_reach_accounts_secrets_settings_or_other_tokens(env, method: str, path: str) -> None:  # type: ignore[no-untyped-def]
    c, h, _ = env
    t = bearer(await mint(c, h))  # an admin's token with every scope: still kept out
    r = await c.request(method, f"{API}{path}", headers=t, json={} if method != "GET" else None)
    assert r.status_code == 403 and r.json()["code"] == "not_available_to_tokens", (path, r.status_code, r.text)
    # the same endpoint is reachable with a signed-in session (so the wall is the token, not a missing route)
    ok = await c.request(method, f"{API}{path}", headers=h, json={} if method != "GET" else None)
    assert ok.status_code != 403 or ok.json()["code"] != "not_available_to_tokens"


async def test_a_token_is_no_stronger_than_its_owner(env) -> None:  # type: ignore[no-untyped-def]
    c, h, _ = env
    viewer = await invite_user(c, h, "v@example.com", "viewer")
    t = bearer(await mint(c, viewer))  # every scope, but the owner is a viewer
    assert (await c.get(f"{API}/projects", headers=t)).status_code == 200
    r = await c.post(f"{API}/projects", headers=t, json={"name": "nope"})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"


async def test_bad_expired_revoked_and_orphaned_tokens_are_refused(env) -> None:  # type: ignore[no-untyped-def]
    c, h, live = env
    for bad in ("ocp_nonsense", "ocp_", "Bearer", "ocp_" + "a" * 43):
        r = await c.get(f"{API}/projects", headers={"Authorization": f"Bearer {bad}"})
        assert r.status_code == 401, bad
    t = await mint(c, h)
    async with live.app.state.sessionmaker() as s:
        await s.execute(
            update(ApiToken)
            .where(ApiToken.id == uuid.UUID(t["id"]))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await s.commit()
    r = await c.get(f"{API}/projects", headers=bearer(t))
    assert r.status_code == 401 and r.json()["code"] == "invalid_token"

    t2 = await mint(c, h, name="second")
    assert (await c.get(f"{API}/projects", headers=bearer(t2))).status_code == 200
    assert (await c.delete(f"{API}/tokens/{t2['id']}", headers=h)).status_code == 204
    assert (await c.get(f"{API}/projects", headers=bearer(t2))).status_code == 401  # revoked: immediately
    assert [x["revoked"] for x in (await c.get(f"{API}/tokens", headers=h)).json() if x["id"] == t2["id"]] == [True]

    ed = await invite_user(c, h, "e@example.com", "editor")
    t3 = await mint(c, ed, name="editor's")
    uid = (await c.get(f"{API}/auth/me", headers=ed)).json()["id"]
    assert (await c.patch(f"{API}/users/{uid}", headers=h, json={"is_active": False})).status_code == 200
    assert (
        await c.get(f"{API}/projects", headers=bearer(t3))
    ).status_code == 401  # deactivating the person ends their tokens


async def test_nobody_can_see_or_revoke_someone_elses_token(env) -> None:  # type: ignore[no-untyped-def]
    c, h, _ = env
    other = await invite_user(c, h, "o@example.com", "editor")
    mine = await mint(c, h)
    assert (await c.get(f"{API}/tokens", headers=other)).json() == []
    assert (await c.delete(f"{API}/tokens/{mine['id']}", headers=other)).status_code == 404
    assert (await c.get(f"{API}/projects", headers=bearer(mine))).status_code == 200


async def test_token_validation(env) -> None:  # type: ignore[no-untyped-def]
    c, h, _ = env
    for body in ({"name": "", "scopes": ["read"]}, {"name": "x", "scopes": []}, {"name": "x", "scopes": ["publish"]},
                 {"name": "x", "scopes": ["read", "admin"]}, {"name": "x", "scopes": ["read"], "days": 0},
                 {"name": "x", "scopes": ["read"], "days": 366}, {"name": "y" * 101, "scopes": ["read"]}):  # fmt: skip
        r = await c.post(f"{API}/tokens", headers=h, json=body)
        assert r.status_code in (400, 422), (body, r.text)
    t = await mint(c, h, days=7)
    exp = datetime.fromisoformat(t["expires_at"])
    assert timedelta(days=6, hours=23) < exp - datetime.now(UTC) < timedelta(days=7, minutes=1)  # never permanent


async def test_a_token_is_rate_limited_on_its_own(env) -> None:  # type: ignore[no-untyped-def]
    c, h, live = env
    live.app.state.settings.api_token_rate_limit_per_minute = 3
    try:
        a, b = bearer(await mint(c, h, name="a")), bearer(await mint(c, h, name="b"))
        codes = [(await c.get(f"{API}/projects", headers=a)).status_code for _ in range(5)]
        assert codes == [200, 200, 200, 429, 429]
        limited = await c.get(f"{API}/projects", headers=a)
        assert limited.json()["code"] == "rate_limited" and int(limited.headers["retry-after"]) >= 1
        assert (await c.get(f"{API}/projects", headers=b)).status_code == 200  # another token is not affected
        assert (await c.get(f"{API}/auth/me", headers=h)).status_code == 200  # nor is a signed-in session
    finally:
        live.app.state.settings.api_token_rate_limit_per_minute = 120


async def test_every_token_call_is_audited_without_secrets(env) -> None:  # type: ignore[no-untyped-def]
    c, h, live = env
    t = await mint(c, h)
    pid = await make_project(c, h)
    await c.get(f"{API}/projects", headers={**bearer(t), "X-MCP-Tool": "list_projects"})
    await c.post(f"{API}/projects", headers={**bearer(t), "X-MCP-Tool": "create_project"}, json={"name": "via mcp"})
    await c.get(f"{API}/users", headers=bearer(t))  # refused calls are recorded too
    async with live.app.state.sessionmaker() as s:
        rows = (
            (await s.execute(select(AuditLog).where(AuditLog.actor_kind == "mcp").order_by(AuditLog.created_at)))
            .scalars()
            .all()
        )
        used = (await s.execute(select(ApiToken.last_used_at))).scalar_one()
        everything = " ".join(
            str(r.details) + str(r.target_id) + r.action for r in (await s.execute(select(AuditLog))).scalars()
        )
    assert [r.action for r in rows] == ["mcp.list_projects", "mcp.create_project", "api_token.call"]
    assert [r.details["status"] for r in rows] == [200, 201, 403]  # type: ignore[index]
    assert rows[1].details["method"] == "POST" and rows[1].details["token_name"] == "Claude Desktop"  # type: ignore[index]
    assert all(r.actor_id for r in rows) and used is not None
    assert t["token"] not in everything and t["token"][4:] not in everything  # the secret is nowhere in the log
    assert pid  # silence: project made through the session is not an mcp row
    assert {r.actor_kind for r in rows} == {"mcp"}


# ------------------------------------------------------------------------------------------------ two-step delete
async def ask(c, t, pid: str, action: str = "delete_project"):  # type: ignore[no-untyped-def]
    return await c.post(f"{API}/confirmations", headers=bearer(t), json={"action": action, "target_id": pid})


async def drop(c, t, pid: str, code: str | None, name: str = "Podcast"):  # type: ignore[no-untyped-def]
    h = {**bearer(t), **({"X-Confirmation-Token": code} if code else {})}
    return await c.request("DELETE", f"{API}/projects/{pid}", headers=h, json={"confirm_name": name})


async def test_a_token_cannot_delete_a_project_in_one_call(env) -> None:  # type: ignore[no-untyped-def]
    c, h, live = env
    t = await mint(c, h)
    pid = await make_project(c, h)
    r = await drop(c, t, pid, None)
    assert r.status_code == 403 and r.json()["code"] == "confirmation_required"
    async with live.app.state.sessionmaker() as s:
        assert await s.get(Project, uuid.UUID(pid)) is not None

    step1 = await ask(c, t, pid)
    assert step1.status_code == 201
    body = step1.json()
    assert "Podcast" in body["summary"] and "0 videos" in body["summary"] and "cannot be undone" in body["summary"]
    assert body["action"] == "delete_project" and body["target_id"] == pid
    assert 290 < (datetime.fromisoformat(body["expires_at"]) - datetime.now(UTC)).total_seconds() <= 300  # five minutes
    async with live.app.state.sessionmaker() as s:
        assert await s.get(Project, uuid.UUID(pid)) is not None  # asking changed nothing

    wrong = await drop(c, t, pid, "not-the-code")
    assert wrong.status_code == 403
    ok = await drop(c, t, pid, body["confirmation_token"])
    assert ok.status_code == 204
    async with live.app.state.sessionmaker() as s:
        assert await s.get(Project, uuid.UUID(pid)) is None
    pid2 = await make_project(c, h, "Podcast")
    again = await drop(c, t, pid2, body["confirmation_token"])  # used once, and bound to the first project anyway
    assert again.status_code == 403


async def test_a_confirmation_is_bound_to_one_thing_one_person_one_use_and_five_minutes(env) -> None:  # type: ignore[no-untyped-def]
    c, h, live = env
    t = await mint(c, h)
    a, b = await make_project(c, h, "A"), await make_project(c, h, "B")
    code = (await ask(c, t, a)).json()["confirmation_token"]
    assert (await drop(c, t, b, code, "B")).status_code == 403  # a code for A does not delete B
    other = await invite_user(c, h, "o@example.com", "editor")
    t2 = await mint(c, other, name="theirs")
    assert (await drop(c, t2, a, code, "A")).status_code in (403, 404)  # nor does anyone else's token
    async with live.app.state.sessionmaker() as s:  # time passes
        from app.db.models import McpConfirmation

        await s.execute(update(McpConfirmation).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        await s.commit()
    assert (await drop(c, t, a, code, "A")).status_code == 403
    fresh = (await ask(c, t, a)).json()["confirmation_token"]
    assert (await drop(c, t, a, fresh, "A")).status_code == 204  # a new one works
    assert (await drop(c, t, a, fresh, "A")).status_code in (403, 404)  # and only once


async def test_the_confirmation_step_checks_scope_role_and_input(env) -> None:  # type: ignore[no-untyped-def]
    c, h, _ = env
    pid = await make_project(c, h)
    no_delete = await mint(c, h, scopes=("read", "write"), name="nodel")
    r = await ask(c, no_delete, pid)
    assert r.status_code == 403 and r.json()["code"] == "insufficient_scope"
    full = await mint(c, h, name="full")
    assert (await ask(c, full, pid, "drop_database")).json()["code"] == "unknown_action"
    assert (await ask(c, full, "not-a-uuid")).json()["code"] == "invalid_target"
    assert (await ask(c, full, str(uuid.uuid4()))).status_code == 404
    ed = await invite_user(c, h, "e@example.com", "editor")  # a member who is not the owner may not even ask
    assert (
        await c.post(f"{API}/projects/{pid}/members", headers=h, json={"email": "e@example.com", "role": "editor"})
    ).status_code == 201
    te = await mint(c, ed, name="ed")
    assert (await ask(c, te, pid)).status_code == 403


async def test_a_signed_in_person_still_deletes_with_the_typed_name_only(env) -> None:  # type: ignore[no-untyped-def]
    c, h, live = env
    pid = await make_project(c, h, "Typed")
    wrong = await c.request("DELETE", f"{API}/projects/{pid}", headers=h, json={"confirm_name": "nope"})
    assert wrong.status_code == 400
    r = await c.request("DELETE", f"{API}/projects/{pid}", headers=h, json={"confirm_name": "Typed"})
    assert r.status_code == 204  # the screen has its own confirmation; the second step is only for tokens


async def test_every_response_carries_the_security_headers(env) -> None:  # type: ignore[no-untyped-def]
    c, h, live = env
    r = await c.get(f"{API}/health/live")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert (
        r.headers["referrer-policy"] == "no-referrer"
        and "frame-ancestors 'none'" in r.headers["content-security-policy"]
    )
    assert r.headers["permissions-policy"].startswith("camera=()")
    secure = live.app.state.settings.cookie_secure  # HSTS only when the site is served over HTTPS
    assert ("strict-transport-security" in r.headers) == secure
    denied = await c.get(f"{API}/projects")  # errors carry them too
    assert denied.status_code == 401 and denied.headers["x-content-type-options"] == "nosniff"
