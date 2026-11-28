from __future__ import annotations

import httpx
import pytest

from openclipper_mcp.client import ApiError, Rest
from openclipper_mcp.config import Config

TOKEN = "ocp_SECRETSECRETSECRET1234567890abcdef"


def rest(handler):  # type: ignore[no-untyped-def]
    return Rest("http://api.test", 5, transport=httpx.MockTransport(handler))


def test_config_reads_the_environment_and_strips_trailing_slashes() -> None:
    c = Config.from_env(
        {"OPENCLIPPER_URL": "http://x:8080/", "OPENCLIPPER_PUBLIC_URL": "https://clips.example.org/", "OPENCLIPPER_TOKEN": "t",
         "MCP_PORT": "9000", "MCP_ALLOWED_HOSTS": "clips.example.org, mcp.local:*"}
    )  # fmt: skip
    assert (c.api_url, c.links_base, c.token, c.port) == ("http://x:8080", "https://clips.example.org", "t", 9000)
    assert c.allowed_hosts == ["clips.example.org", "mcp.local:*"]
    d = Config.from_env({})
    assert (
        d.api_url == "http://127.0.0.1:8080" and d.links_base == d.api_url and d.host == "127.0.0.1" and d.token == ""
    )


async def test_a_call_carries_the_token_and_the_tool_name_and_drops_empty_params() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"ok": True})

    r = rest(handler)
    assert await r.call("GET", "/projects", TOKEN, tool="list_projects", params={"cursor": None, "limit": 5}) == {
        "ok": True
    }
    req = seen[0]
    assert req.url.path == "/api/v1/projects" and dict(req.url.params) == {"limit": "5"}
    assert req.headers["authorization"] == f"Bearer {TOKEN}" and req.headers["x-mcp-tool"] == "list_projects"
    await r.aclose()


async def test_no_token_is_refused_before_any_request() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise AssertionError("no request should be sent")

    with pytest.raises(ApiError) as e:
        await rest(handler).call("GET", "/projects", "", tool="x")
    assert e.value.code == "no_token"


@pytest.mark.parametrize(
    ("status", "body", "headers", "expect"),
    [
        (403, {"code": "insufficient_scope", "message": "No write scope.", "details": {"needed": "write"}}, {}, "No write scope."),
        (404, {"code": "not_found", "message": "Project not found"}, {}, "Project not found"),
        (429, {"code": "rate_limited", "message": "Too many requests"}, {"retry-after": "12"}, "Try again in 12 seconds."),
        (500, None, {}, "HTTP 500"),
    ],
)  # fmt: skip
async def test_api_errors_become_short_messages_without_the_token(status, body, headers, expect) -> None:  # type: ignore[no-untyped-def]
    def handler(req: httpx.Request) -> httpx.Response:
        return (
            httpx.Response(status, json=body, headers=headers)
            if body is not None
            else httpx.Response(status, text="boom")
        )

    with pytest.raises(ApiError) as e:
        await rest(handler).call("GET", "/x", TOKEN, tool="t")
    assert expect in str(e.value) and TOKEN not in str(e.value) and e.value.status == status


async def test_204_and_text_bodies_and_network_failures() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/gone"):
            return httpx.Response(204)
        if req.url.path.endswith("/srt"):
            return httpx.Response(200, text="1\n00:00:00,000 --> 00:00:01,000\nHi\n")
        if req.url.path.endswith("/slow"):
            raise httpx.ReadTimeout("x", request=req)
        raise httpx.ConnectError(f"cannot connect {TOKEN}", request=req)

    r = rest(handler)
    assert await r.call("DELETE", "/gone", TOKEN, tool="t") is None
    assert "-->" in await r.call("GET", "/srt", TOKEN, tool="t", text=True)
    with pytest.raises(ApiError, match="did not answer in time"):
        await r.call("GET", "/slow", TOKEN, tool="t")
    with pytest.raises(ApiError) as e:
        await r.call("GET", "/down", TOKEN, tool="t")
    assert "Could not reach OpenClipper" in str(e.value) and TOKEN not in str(
        e.value
    )  # the library's message is not passed on
