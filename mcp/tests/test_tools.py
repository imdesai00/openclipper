"""The tools against a recording fake of the REST API: exactly which calls each one makes, and what it refuses to do."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from mcp.client import Client

from openclipper_mcp.client import Rest
from openclipper_mcp.config import Config
from openclipper_mcp.server import build_server

ID = "11111111-1111-4111-8111-111111111111"
TOKEN = "ocp_" + "a" * 43


class Api:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, str]]] = []
        self.routes: dict[tuple[str, str], Any] = {}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        self.calls.append((req.method, req.url.path.removeprefix("/api/v1"), body, dict(req.headers)))
        hit = self.routes.get((req.method, req.url.path.removeprefix("/api/v1")))
        if hit is None:
            return httpx.Response(404, json={"code": "not_found", "message": "Nothing here"})
        if isinstance(hit, httpx.Response):
            return hit
        return httpx.Response(200, json=hit)


@pytest.fixture
def api() -> Api:
    return Api()


@pytest.fixture
def server(api: Api):  # type: ignore[no-untyped-def]
    cfg = Config(api_url="http://api.test", public_url="https://clips.example.org", token=TOKEN)
    return build_server(cfg, per_request_token=False, rest=Rest(cfg.api_url, 5, transport=httpx.MockTransport(api)))


async def call(server, tool: str, **args: Any):  # type: ignore[no-untyped-def]
    async with Client(server) as c:
        return await c.call_tool(tool, args)


def data(r: Any) -> Any:
    """A tool that can return one of two shapes wraps its answer as {"result": ...}."""
    sc = r.structured_content
    return sc["result"] if isinstance(sc, dict) and set(sc) == {"result"} else sc


def project(**kw: Any) -> dict[str, Any]:
    return {
        "id": ID,
        "name": "Podcast",
        "description": None,
        "owner_id": ID,
        "created_at": "x",
        "my_role": "owner",
        "source_count": 0,
        **kw,
    }


async def test_every_call_carries_the_token_and_the_tool_name(server, api: Api) -> None:  # type: ignore[no-untyped-def]
    api.routes[("GET", "/projects")] = {"items": [project()], "next_cursor": "abc"}
    r = await call(server, "list_projects", limit=5)
    assert not r.is_error and r.structured_content["next_cursor"] == "abc"
    assert (
        r.structured_content["items"][0]["link"] == f"https://clips.example.org/projects/{ID}"
    )  # links use the public address
    method, path, _, headers = api.calls[0]
    assert (method, path) == ("GET", "/projects")
    assert headers["authorization"] == f"Bearer {TOKEN}" and headers["x-mcp-tool"] == "list_projects"


async def test_bad_input_is_refused_before_any_request(server, api: Api) -> None:  # type: ignore[no-untyped-def]
    for tool, args in (("list_projects", {"limit": 0}), ("list_projects", {"limit": 101}), ("get_source_status", {"source_id": "short"}),
                       ("get_transcript", {"source_id": ID, "limit": 0}), ("edit_clip", {"clip_id": ID, "zoom": 9}),
                       ("edit_clip", {"clip_id": ID, "aspect": "4:3"}), ("create_project", {"name": ""}),
                       ("find_highlights", {"source_id": ID, "min_seconds": 1})):  # fmt: skip
        assert (await call(server, tool, **args)).is_error, (tool, args)
    assert api.calls == []


async def test_a_video_needs_a_link_and_the_persons_word_that_they_may_use_it(server, api: Api) -> None:  # type: ignore[no-untyped-def]
    r = await call(server, "add_video_source", project_id=ID)
    assert r.is_error and f"https://clips.example.org/projects/{ID}" in r.content[0].text  # points to the upload page
    r = await call(server, "add_video_source", project_id=ID, url="https://example.com/v.mp4")
    assert r.is_error and "own this video" in r.content[0].text
    assert api.calls == []
    api.routes[("POST", f"/projects/{ID}/sources/link")] = {
        "id": ID,
        "project_id": ID,
        "kind": "link",
        "title": "v",
        "status": "pending",
    }
    ok = await call(
        server,
        "add_video_source",
        project_id=ID,
        url="https://example.com/v.mp4",
        i_have_the_right_to_use_this_video=True,
    )
    assert not ok.is_error and api.calls[0][2] == {"url": "https://example.com/v.mp4", "attested": True}


async def test_delete_project_is_two_steps_and_step_one_deletes_nothing(server, api: Api) -> None:  # type: ignore[no-untyped-def]
    api.routes[("POST", "/confirmations")] = {
        "summary": "Delete Podcast",
        "confirmation_token": "CODE",
        "expires_at": "soon",
    }
    api.routes[("GET", f"/projects/{ID}")] = project()
    api.routes[("DELETE", f"/projects/{ID}")] = httpx.Response(204)
    one = await call(server, "delete_project", project_id=ID)
    assert data(one)["done"] is False and data(one)["confirmation_token"] == "CODE"
    assert [c[0] for c in api.calls] == ["POST"]  # asking only asked
    api.calls.clear()
    two = await call(server, "delete_project", project_id=ID, confirmation_token="CODE")
    assert data(two)["done"] is True
    delete = next(c for c in api.calls if c[0] == "DELETE")
    assert delete[3]["x-confirmation-token"] == "CODE" and delete[2] == {
        "confirm_name": "Podcast"
    }  # the real name, from the API


async def test_edit_saves_a_new_version_on_top_of_the_current_one_and_builds_the_crop(server, api: Api) -> None:  # type: ignore[no-untyped-def]
    clip = {"id": ID, "project_id": ID, "source_id": ID, "title": "T", "current_version": 4, "template_name": None, "renders": [],
            "version": {"start_ms": 1000, "end_ms": 9000, "aspect": "9:16", "crop": {"mode": "fill", "zoom": 1.2, "keyframes": []}}}  # fmt: skip
    api.routes[("GET", f"/clips/{ID}")] = clip
    api.routes[("POST", f"/clips/{ID}/versions")] = {
        **clip,
        "current_version": 5,
        "version": {**clip["version"], "aspect": "1:1"},
    }
    r = await call(server, "edit_clip", clip_id=ID, aspect="1:1", zoom=2, center_x=0.25)
    assert not r.is_error and r.structured_content["version"] == 5
    body = next(c for c in api.calls if c[0] == "POST")[2]
    assert body["base_version"] == 4 and body["aspect"] == "1:1"  # saved on top of what it just read
    assert body["crop"] == {"mode": "fill", "zoom": 2, "keyframes": [{"t_ms": 0, "cx": 0.25, "cy": 0.5}]}
    assert (await call(server, "edit_clip", clip_id=ID)).is_error  # nothing to change


async def test_a_download_link_is_absolute_and_qc_problems_are_listed(server, api: Api) -> None:  # type: ignore[no-untyped-def]
    render = {"id": ID, "kind": "final", "version": 1, "state": "done", "qc_status": "warn", "width": 1080, "height": 1920,
              "download_url": "/api/v1/media/abc?t=TOK&dl=1",
              "qc_report": {"checks": [{"check": "loudness", "severity": "warn", "message": "A bit quiet."},
                                       {"check": "dimensions", "severity": "pass", "message": "1080x1920."}]}}  # fmt: skip
    api.routes[("GET", f"/clips/{ID}")] = {"id": ID, "project_id": ID, "source_id": ID, "title": "T", "current_version": 1,
        "template_name": "Clean", "renders": [render], "version": {"start_ms": 0, "end_ms": 5000, "aspect": "9:16", "crop": {}}}  # fmt: skip
    r = (await call(server, "get_clip", clip_id=ID)).structured_content["renders"][0]
    assert r["download_url"] == "https://clips.example.org/api/v1/media/abc?t=TOK&dl=1"
    assert r["qc_problems"] == ["A bit quiet."]  # only the warnings and failures


async def test_an_api_refusal_reaches_the_model_as_a_plain_reason(server, api: Api) -> None:  # type: ignore[no-untyped-def]
    api.routes[("POST", "/projects")] = httpx.Response(
        403, json={"code": "insufficient_scope", "message": "No 'write' scope."}
    )
    r = await call(server, "create_project", name="x")
    assert r.is_error and "No 'write' scope." in r.content[0].text and TOKEN not in r.content[0].text


async def test_the_transcript_is_kept_unless_forced(server, api: Api) -> None:  # type: ignore[no-untyped-def]
    api.routes[("GET", f"/sources/{ID}/transcript")] = {"transcript": {}, "offset": 0, "segments": []}
    r = await call(server, "start_video_analysis", source_id=ID)
    assert r.structured_content["reused"] is True and [c[0] for c in api.calls] == ["GET"]  # nothing was started
    api.calls.clear()
    api.routes[("POST", f"/sources/{ID}/transcribe")] = {
        "reused": False,
        "reason": "",
        "job": {"id": ID, "kind": "transcribe_source", "status": "queued", "stages": []},
    }
    r = await call(server, "start_video_analysis", source_id=ID, force=True)
    assert r.structured_content["job"]["status"] == "queued" and api.calls[0][2] == {"language": None, "force": True}


async def test_the_tool_list_has_no_publishing_and_no_path_arguments(server) -> None:  # type: ignore[no-untyped-def]
    async with Client(server) as c:
        tools = (await c.list_tools()).tools
    names = {t.name for t in tools}
    assert not {"publish_clip", "schedule_clip"} & names and len(names) == 21
    for t in tools:
        assert not [k for k in t.input_schema.get("properties", {}) if "path" in k or "file" in k]
        assert t.description and len(t.description) > 20  # Claude chooses tools by reading these
