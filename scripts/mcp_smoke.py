#!/usr/bin/env python3
"""Check a running OpenClipper stack's MCP container end to end, over HTTP, with a real token.

    OC_EMAIL=you@example.com OC_PASSWORD=... mcp/.venv/bin/python scripts/mcp_smoke.py

It signs in, makes a short-lived token, makes a project through the MCP tools, then deletes it with the two-step
confirmation, and revokes the token. It leaves nothing behind. Defaults match `docker compose --profile mcp up`
with HTTP_PORT=8080 (set OC_URL / MCP_URL if yours differ)."""

from __future__ import annotations

import asyncio
import os
import sys

import httpx
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = os.environ.get("OC_URL", "http://127.0.0.1:8080").rstrip("/")
MCP = os.environ.get("MCP_URL", "http://127.0.0.1:8765/mcp")


def check(ok: bool, what: str) -> None:
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        raise SystemExit(1)


async def main() -> None:
    email, password = os.environ.get("OC_EMAIL"), os.environ.get("OC_PASSWORD")
    if not email or not password:
        sys.exit("Set OC_EMAIL and OC_PASSWORD (an existing account).")
    async with httpx.AsyncClient(base_url=f"{URL}/api/v1", timeout=30) as c:
        r = await c.post("/auth/login", json={"email": email, "password": password})
        check(r.status_code == 200, "signed in")
        jwt = {"Authorization": f"Bearer {r.json()['access_token']}"}
        t = await c.post("/tokens", headers=jwt, json={"name": "mcp smoke", "scopes": ["read", "write", "delete"], "days": 1})
        check(t.status_code == 201, "made a one-day token")
        token, token_id = t.json()["token"], t.json()["id"]
        try:
            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as hc:
                async with streamable_http_client(MCP, http_client=hc) as st, ClientSession(st[0], st[1]) as s:
                    await s.initialize()
                    names = {x.name for x in (await s.list_tools()).tools}
                    check(len(names) == 21 and not {"publish_clip", "schedule_clip"} & names, f"{len(names)} tools, none publish")
                    p = await s.call_tool("create_project", {"name": "MCP smoke (safe to delete)"})
                    check(not p.is_error, "create_project")
                    pid = p.structured_content["id"]
                    one = await s.call_tool("delete_project", {"project_id": pid})
                    step = one.structured_content["result"]
                    check(step["done"] is False, "delete_project step one deletes nothing")
                    listed = await s.call_tool("list_projects", {})
                    check(pid in str(listed.structured_content), "the project is still there after step one")
                    two = await s.call_tool("delete_project", {"project_id": pid, "confirmation_token": step["confirmation_token"]})
                    check(two.structured_content["result"]["done"] is True, "delete_project step two")
                    listed = await s.call_tool("list_projects", {})
                    check(pid not in str(listed.structured_content), "the project is gone")
            async with httpx2.AsyncClient(timeout=10) as hc:
                r2 = await hc.post(MCP, json={}, headers={"Host": "evil.example.com", "Accept": "application/json, text/event-stream"})
                check(r2.status_code in (400, 403, 421), f"an unknown Host header is refused (HTTP {r2.status_code})")
        finally:
            await c.delete(f"/tokens/{token_id}", headers=jwt)
            print("ok   token revoked")


if __name__ == "__main__":
    asyncio.run(main())
