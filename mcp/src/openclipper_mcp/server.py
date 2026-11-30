from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from openclipper_mcp import tools
from openclipper_mcp.client import Rest
from openclipper_mcp.config import Config


def _bearer(ctx: Context) -> str:
    """HTTP transport: the token the caller sent. It is passed on to the API and never stored or logged here."""
    request: Any = ctx.request_context.request  # the Starlette request on HTTP, None on stdio
    headers = getattr(request, "headers", None) or {}
    value = headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def build_server(cfg: Config, *, per_request_token: bool, rest: Rest | None = None) -> MCPServer:
    """`per_request_token` is True for HTTP (each caller brings their own token) and False for stdio (one person, one token
    from the environment)."""
    owned = rest is None  # only close what this function made; a client handed in belongs to the caller
    client = rest or Rest(cfg.api_url, cfg.timeout_s)

    @contextlib.asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[dict[str, Any]]:
        try:
            yield {}
        finally:
            if owned:
                await client.aclose()

    server = MCPServer(
        "OpenClipper",
        instructions=tools.INSTRUCTIONS,
        version="0.1.0",
        lifespan=lifespan,
    )
    tools.build(server, client, cfg, _bearer if per_request_token else (lambda _ctx: cfg.token))
    return server


def http_security(cfg: Config) -> TransportSecuritySettings:
    """DNS-rebinding protection stays on. Besides localhost, only the hosts the operator listed are accepted."""
    local = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    hosts = [*local, *cfg.allowed_hosts]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=[f"http://{h}" for h in hosts] + [f"https://{h}" for h in hosts],
    )
