from __future__ import annotations

import argparse
import sys

from openclipper_mcp.config import Config
from openclipper_mcp.server import build_server, http_security


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="openclipper-mcp", description="OpenClipper MCP server")
    ap.add_argument("transport", choices=["stdio", "http"], help="stdio for Claude Desktop; http for a remote client")
    args = ap.parse_args(argv)
    cfg = Config.from_env()

    if args.transport == "stdio":
        if not cfg.token:
            print("OPENCLIPPER_TOKEN is not set. Make a token in OpenClipper under API tokens.", file=sys.stderr)
            return 2
        build_server(cfg, per_request_token=False).run("stdio")
        return 0

    if cfg.host not in ("127.0.0.1", "localhost", "::1"):
        print(
            f"Listening on {cfg.host}:{cfg.port}. This speaks plain HTTP: put HTTPS in front of it before exposing it, "
            "and keep your API token secret.",
            file=sys.stderr,
        )
    build_server(cfg, per_request_token=True).run(
        "streamable-http", host=cfg.host, port=cfg.port, transport_security=http_security(cfg)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
