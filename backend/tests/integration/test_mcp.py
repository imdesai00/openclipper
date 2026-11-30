"""The MCP server driven by the SDK's own client, against the real API, Postgres, Celery workers and ffmpeg. The model is a
scripted HTTP server. What this proves: the whole workflow works through tools only, the two-step delete holds, tokens and
scopes are respected, every call is audited by tool name, and the HTTP transport keeps each caller's token separate.
It does NOT prove Claude Desktop itself works with it (that cannot be run here)."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select, update

from app.db.models import AuditLog, ProcessingJob
from tests.clip_helpers import ready_source, run
from tests.fake_llm import FakeLLM
from tests.helpers import API, add_provider, discover, invite_user, route, setup_admin
from tests.integration.test_automation import answer

pytestmark = pytest.mark.integration
LLM_KEY = "llm:heartbeat"
EXPECTED = {
    "list_projects", "create_project", "delete_project", "add_video_source", "list_sources", "get_source_status",
    "start_video_analysis", "get_transcript", "find_highlights", "get_highlights", "create_clip", "list_clips", "get_clip",
    "edit_clip", "generate_captions", "generate_metadata", "get_metadata", "render_clip", "get_job_status",
    "get_usage_report", "get_storage_report",
}  # fmt: skip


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
        hs = await c.put(f"{API}/highlights/settings", headers=admin, json={"min_seconds": 5, "max_seconds": 15})
        assert hs.status_code == 200, hs.text
        yield c, admin, live


async def mint(c, h, scopes=("read", "write", "delete"), name="Claude Desktop") -> str:  # type: ignore[no-untyped-def]
    r = await c.post(f"{API}/tokens", headers=h, json={"name": name, "scopes": list(scopes)})
    assert r.status_code == 201, r.text
    return str(r.json()["token"])


@asynccontextmanager
async def stdio(url: str, token: str | None) -> AsyncIterator[ClientSession]:
    env = {"OPENCLIPPER_URL": url, "OPENCLIPPER_TIMEOUT_S": "60", "PATH": os.environ.get("PATH", "")}
    if token:
        env["OPENCLIPPER_TOKEN"] = token
    params = StdioServerParameters(command=sys.executable, args=["-m", "openclipper_mcp", "stdio"], env=env)
    async with stdio_client(params) as streams, ClientSession(streams[0], streams[1]) as s:
        await s.initialize()
        yield s


async def ok(s: ClientSession, tool: str, /, **args: Any) -> Any:
    r = await s.call_tool(tool, args)
    assert not r.is_error, f"{tool} failed: {[getattr(x, 'text', x) for x in r.content]}"
    sc = r.structured_content
    return sc["result"] if isinstance(sc, dict) and set(sc) == {"result"} else sc


async def fail(s: ClientSession, tool: str, /, **args: Any) -> str:
    r = await s.call_tool(tool, args)
    assert r.is_error, f"{tool} was expected to fail but returned {r.structured_content}"
    return " ".join(getattr(x, "text", "") for x in r.content)


async def wait_job(s: ClientSession, job_id: str, timeout: float = 240) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while True:
        j = await ok(s, "get_job_status", job_id=job_id)
        if j["status"] in ("succeeded", "failed", "cancelled"):
            return dict(j)
        assert time.monotonic() < end, j
        await asyncio.sleep(0.5)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# ------------------------------------------------------------------------------------------------ the workflow
async def test_the_whole_workflow_runs_through_tools_alone(env, red_blue: Path, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    c, admin, live = env
    token = await mint(c, admin)
    async with stdio(live.url, token) as s:
        tools = {t.name: t for t in (await s.list_tools()).tools}
        assert set(tools) == EXPECTED
        assert not {"publish_clip", "schedule_clip"} & set(tools)  # publishing is not built (D-084)
        for t in tools.values():  # no server path anywhere in any input (D-083)
            assert not [k for k in t.input_schema.get("properties", {}) if "path" in k or "file" in k], t.name

        proj = await ok(s, "create_project", name="Podcast", description="weekly")
        assert proj["my_role"] == "owner" and proj["link"].endswith(f"/projects/{proj['id']}")
        assert [p["id"] for p in (await ok(s, "list_projects"))["items"]] == [proj["id"]]

        # A file cannot go through a tool call: the person uploads it (here through the real upload API).
        up = await fail(s, "add_video_source", project_id=proj["id"])
        assert "upload" in up and f"/projects/{proj['id']}" in up
        att = await fail(s, "add_video_source", project_id=proj["id"], url="https://example.com/v.mp4")
        assert "own this video" in att  # refused before anything is sent: the person must say they have the right
        sid = await ready_source(c, admin, proj["id"], live, red_blue)
        async with live.app.state.sessionmaker() as db:  # the helper stores a transcript as if recognition had run;
            await db.execute(
                update(ProcessingJob).where(ProcessingJob.kind == "transcribe_source").values(status="succeeded")
            )
            await db.commit()  # make its job row say so, or "jobs are running" would (rightly) block the delete below
        src = await ok(s, "get_source_status", source_id=sid)
        assert src["status"] == "ready" and src["has_video"] is True
        assert [x["id"] for x in (await ok(s, "list_sources", project_id=proj["id"]))["items"]] == [sid]

        st = await ok(
            s, "start_video_analysis", source_id=sid
        )  # the test already stored a transcript: kept, not redone
        assert st["reused"] is True and st["job"] is None
        tr = await ok(s, "get_transcript", source_id=sid, limit=2)
        assert tr["returned"] == 2 and tr["next_offset"] == 2 and tr["total_segments"] == 6
        assert "Welcome back" in tr["segments"][0]["text"]
        rest = await ok(s, "get_transcript", source_id=sid, offset=tr["next_offset"], limit=100)
        assert rest["next_offset"] is None and rest["returned"] == 4

        started = await ok(s, "find_highlights", source_id=sid, what_to_look_for="surprising facts")
        assert started["reused"] is False
        assert (await wait_job(s, started["job"]["id"]))["status"] == "succeeded"
        hl = await ok(s, "get_highlights", source_id=sid)
        assert [h["rank"] for h in hl["candidates"]][:2] == [1, 2] and hl["candidates"][0]["text"]
        again = await ok(s, "find_highlights", source_id=sid, what_to_look_for="surprising facts")
        assert again["reused"] is True  # same request, answered from the stored run

        clip = await ok(s, "create_clip", source_id=sid, highlight_id=hl["candidates"][0]["id"])
        assert clip["version"] == 1 and clip["aspect"] == "9:16"
        same = await ok(s, "create_clip", source_id=sid, highlight_id=hl["candidates"][0]["id"])
        assert same["id"] == clip["id"]  # asking twice does not make a duplicate
        edited = await ok(
            s, "edit_clip", clip_id=clip["id"], aspect="1:1", zoom=1.5, center_x=0.25, title="Sleep beats diet"
        )
        assert (edited["version"], edited["aspect"], edited["title"]) == (2, "1:1", "Sleep beats diet")
        assert "Nothing to change" in await fail(s, "edit_clip", clip_id=clip["id"])

        cap = await ok(s, "generate_captions", clip_id=clip["id"], template="Karaoke")
        assert cap["version"] == 3 and cap["template"] == "Karaoke" and "-->" in cap["srt"]
        assert "Unknown template" in await fail(s, "generate_captions", clip_id=clip["id"], template="Nope")

        gm = await ok(s, "generate_metadata", clip_id=clip["id"])
        assert (await wait_job(s, gm["job"]["id"]))["status"] == "succeeded"
        meta = await ok(s, "get_metadata", clip_id=clip["id"])
        assert {p["platform"] for p in meta["platforms"]} == {"generic", "youtube", "instagram"}
        assert all(p["title"] for p in meta["platforms"])

        rj = await ok(s, "render_clip", clip_id=clip["id"])
        assert rj["reused"] is False
        assert (await wait_job(s, rj["job"]["id"], 300))["status"] == "succeeded"
        final = await ok(s, "get_clip", clip_id=clip["id"])
        render = [r for r in final["renders"] if r["kind"] == "final"][0]
        assert (
            render["state"] == "done"
            and render["qc_status"] in ("pass", "warn")
            and (render["width"], render["height"]) == (1080, 1080)
        )
        assert render["download_url"].startswith(live.url)  # an absolute, temporary link
        mp4 = tmp_path / "out.mp4"
        async with httpx.AsyncClient(timeout=60) as dl:
            r = await dl.get(render["download_url"])
        assert r.status_code == 200
        mp4.write_bytes(r.content)
        info = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(mp4)]).stdout)
        v = [x for x in info["streams"] if x["codec_type"] == "video"][0]
        assert (v["codec_name"], v["width"], v["height"]) == ("h264", 1080, 1080)  # a real file, probed

        assert (await ok(s, "list_clips", source_id=sid))[0]["version"] == 3
        store = await ok(s, "get_storage_report")
        assert store["clips"] == 1 and store["clips_rendered"] == 1 and store["storage_bytes"] > 0
        assert "fake" in json.dumps((await ok(s, "get_usage_report", days=7))["by_model"])  # admin token: allowed

        # Two steps to delete. Step one changes nothing and says what would happen.
        step1 = await ok(s, "delete_project", project_id=proj["id"])
        assert step1["done"] is False and "Podcast" in step1["summary"] and "1 video" in step1["summary"]
        assert (await ok(s, "get_source_status", source_id=sid))["status"] == "ready"  # still there
        assert "wrong" in await fail(s, "delete_project", project_id=proj["id"], confirmation_token="x" * 30)
        gone = await ok(s, "delete_project", project_id=proj["id"], confirmation_token=step1["confirmation_token"])
        assert gone["done"] is True
        assert (await ok(s, "list_projects"))["items"] == []
        # the project is gone, so a second attempt (even with the used code) finds nothing to delete
        again = await fail(s, "delete_project", project_id=proj["id"], confirmation_token=step1["confirmation_token"])
        assert "not found" in again.lower()

    # Every call is on record, by tool name, and the token is nowhere in the log.
    async with live.app.state.sessionmaker() as db:
        rows = (await db.execute(select(AuditLog).where(AuditLog.actor_kind == "mcp"))).scalars().all()
        everything = " ".join(
            f"{r.action}{r.details}{r.target_id}" for r in (await db.execute(select(AuditLog))).scalars()
        )
    names = {r.action for r in rows}
    assert {
        f"mcp.{n}"
        for n in (
            "create_project",
            "get_transcript",
            "find_highlights",
            "render_clip",
            "delete_project",
            "get_job_status",
        )
    } <= names
    assert token not in everything and token[4:] not in everything


async def test_failures_are_clear_and_scopes_are_respected(env) -> None:  # type: ignore[no-untyped-def]
    c, admin, live = env
    # No token at all: the server refuses to start rather than start and fail every call.
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "openclipper_mcp", "stdio",
        env={"PATH": os.environ.get("PATH", ""), "OPENCLIPPER_URL": live.url},
        stderr=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
    )  # fmt: skip
    _, err = await asyncio.wait_for(proc.communicate(), timeout=30)
    assert proc.returncode == 2 and b"OPENCLIPPER_TOKEN is not set" in err
    async with stdio(live.url, "ocp_" + "z" * 43) as s:
        assert "invalid, revoked or expired" in await fail(s, "list_projects")
    ro = await mint(c, admin, scopes=("read",), name="read only")
    async with stdio(live.url, ro) as s:
        assert (await ok(s, "list_projects"))["items"] == []
        msg = await fail(s, "create_project", name="x")
        assert "'write' scope" in msg
        missing = await fail(s, "get_job_status", job_id="00000000-0000-0000-0000-000000000000")
        assert "not found" in missing.lower()
        bad = await s.call_tool("get_transcript", {"source_id": "short"})  # input validation happens before any call
        assert bad.is_error
    editor = await invite_user(c, admin, "e@example.com", "editor")
    et = await mint(c, editor, name="editor")
    async with stdio(live.url, et) as s:
        assert (
            "administrator" in (await fail(s, "get_usage_report")).lower()
            or "permission" in (await fail(s, "get_usage_report")).lower()
        )


# ------------------------------------------------------------------------------------------------ HTTP transport
@asynccontextmanager
async def http_server(api_url: str, host_header_ok: bool = True) -> AsyncIterator[str]:
    port = free_port()
    env = {**os.environ, "OPENCLIPPER_URL": api_url, "MCP_HOST": "127.0.0.1", "MCP_PORT": str(port)}
    env.pop("OPENCLIPPER_TOKEN", None)  # HTTP never uses a server-wide token
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "openclipper_mcp", "http", env=env, stderr=asyncio.subprocess.PIPE
    )
    try:
        end = time.monotonic() + 30
        while time.monotonic() < end:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert proc.returncode is None, (await proc.stderr.read()).decode() if proc.stderr else ""
            await asyncio.sleep(0.2)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        proc.terminate()
        await asyncio.wait_for(proc.wait(), timeout=10)


@asynccontextmanager
async def over_http(url: str, token: str | None) -> AsyncIterator[ClientSession]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx2.AsyncClient(headers=headers, timeout=60) as hc:
        async with streamable_http_client(url, http_client=hc) as streams, ClientSession(streams[0], streams[1]) as s:
            await s.initialize()
            yield s


async def test_http_transport_keeps_each_callers_token_separate(env) -> None:  # type: ignore[no-untyped-def]
    c, admin, live = env
    first = await invite_user(c, admin, "a@example.com", "editor")  # an admin sees every project: use two editors
    second = await invite_user(c, admin, "b@example.com", "editor")
    ta, tb = await mint(c, first, name="a"), await mint(c, second, name="b")
    async with http_server(live.url) as url:
        async with over_http(url, ta) as a, over_http(url, tb) as b:
            await ok(a, "create_project", name="First's")
            await ok(b, "create_project", name="Second's")
            assert [p["name"] for p in (await ok(a, "list_projects"))["items"]] == [
                "First's"
            ]  # no mix-up between callers
            assert [p["name"] for p in (await ok(b, "list_projects"))["items"]] == ["Second's"]
            assert {t.name for t in (await a.list_tools()).tools} == EXPECTED
        async with over_http(url, None) as anon:
            assert "No API token" in await fail(anon, "list_projects")  # no Authorization header: refused
        async with httpx.AsyncClient(timeout=10) as raw:
            r = await raw.post(url, headers={"Host": "evil.example.com", "Content-Type": "application/json",
                                             "Accept": "application/json, text/event-stream"}, json={})  # fmt: skip
            assert r.status_code in (400, 403, 421)  # DNS-rebinding protection: an unknown Host is not served
