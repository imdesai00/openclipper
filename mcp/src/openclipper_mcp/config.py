from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Config:
    api_url: str = "http://127.0.0.1:8080"  # where the OpenClipper API (or the nginx in front of it) is
    public_url: str = ""  # what to put in links shown to people; defaults to api_url
    token: str = ""  # stdio only: the person's API token. HTTP uses the token each caller sends.
    timeout_s: float = 60.0
    host: str = "127.0.0.1"  # HTTP transport bind address
    port: int = 8765
    allowed_hosts: list[str] = field(default_factory=list)  # extra Host headers the HTTP transport accepts

    @property
    def links_base(self) -> str:
        return (self.public_url or self.api_url).rstrip("/")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Config:
        e = os.environ if env is None else env
        hosts = [h.strip() for h in e.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
        return cls(
            api_url=e.get("OPENCLIPPER_URL", cls.api_url).rstrip("/"),
            public_url=e.get("OPENCLIPPER_PUBLIC_URL", "").rstrip("/"),
            token=e.get("OPENCLIPPER_TOKEN", ""),
            timeout_s=float(e.get("OPENCLIPPER_TIMEOUT_S", "60")),
            host=e.get("MCP_HOST", cls.host),
            port=int(e.get("MCP_PORT", str(cls.port))),
            allowed_hosts=hosts,
        )
