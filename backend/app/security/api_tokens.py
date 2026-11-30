"""Pure helpers for API tokens: making and hashing them, and what they are allowed to reach. No I/O."""

from __future__ import annotations

import hashlib
import secrets

PREFIX = "ocp_"
SCOPES = ("read", "write", "delete")  # there is no "publish" scope until publishing exists (D-084)
MAX_DAYS = 365
DEFAULT_DAYS = 90

# What a token may call, relative to /api/v1. Anything else (sign-in, users, tokens, providers and their keys, settings,
# the emergency pause, webhooks, uploads, the live socket) needs a signed-in session. Allow-list, not deny-list: a new
# endpoint is out of reach for tokens until someone decides it should not be.
ALLOWED_PREFIXES = (
    "/projects",
    "/sources",
    "/jobs",
    "/highlights",
    "/clips",
    "/templates",
    "/dashboard",
    "/usage",
    "/automation/rules",
    "/automation/runs",
    "/automation/status",
    "/notifications",
    "/confirmations",
)
DENIED_PATHS = ("/highlights/settings",)  # admin configuration, not a workflow step


def new_token() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def display_prefix(raw: str) -> str:
    return raw[: len(PREFIX) + 6]


def is_api_token(raw: str) -> bool:
    return raw.startswith(PREFIX)


def scope_for(method: str) -> str:
    m = method.upper()
    if m in ("GET", "HEAD", "OPTIONS"):
        return "read"
    if m == "DELETE":
        return "delete"
    return "write"  # POST, PUT, PATCH


def path_allowed(path: str) -> bool:
    """`path` is relative to /api/v1 and starts with a slash."""
    if any(path == d or path.startswith(d + "/") for d in DENIED_PATHS):
        return False
    return any(path == p or path.startswith(p + "/") for p in ALLOWED_PREFIXES)
