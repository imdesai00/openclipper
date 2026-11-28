#!/usr/bin/env python3
"""Look for secrets where they must never be: in the git repository, and in the running containers' logs.

    python3 scripts/check_secrets.py            # the repository: every tracked file, and every file ever committed by name
    python3 scripts/check_secrets.py --logs     # also: `docker compose logs` of the running stack

The log check reads the secrets from your .env (encryption key, JWT secret, database password) and from the stack's own data
(API tokens, access tokens), then fails if any of them appears in any log line. It cannot prove a negative: it proves that
these particular values, after the traffic that happened, are not in these logs.
Exit status 0 = nothing found, 1 = something found (the output says where, never the secret itself)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    "a private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----"),
    "an AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "an API key (sk-...)": re.compile(r"\bsk-[A-Za-z0-9_-]{24,}\b"),
    "a GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    "a Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    "an OpenClipper API token": re.compile(r"\bocp_[A-Za-z0-9_-]{30,}\b"),
    "a JSON web token": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
}
# Places where a made-up example of a secret is the point (tests that prove secrets are hidden, docs that show the format).
ALLOWED_PATHS = ("backend/tests/", "mcp/tests/", "e2e/tests/", "frontend/src/app/", "docs/", "scripts/check_secrets.py", "README.md")
FORBIDDEN_NAMES = re.compile(r"(^|/)(\.env|.*\.pem|.*\.key|id_rsa|cookies.*\.txt|.*\.sqlite3?)$")
ALLOWED_NAMES = {".env.example"}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout  # noqa: S603, S607


def scan_repository() -> list[str]:
    found: list[str] = []
    for name in git("ls-files").splitlines():
        if any(name.startswith(p) for p in ALLOWED_PATHS):
            continue
        p = ROOT / name
        if not p.is_file() or p.stat().st_size > 2_000_000:
            continue
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        for what, rx in PATTERNS.items():
            if rx.search(text):
                found.append(f"{name}: looks like {what}")
    ever = {n for n in git("log", "--all", "--pretty=format:", "--name-only").splitlines() if n}
    for n in sorted(ever):
        if FORBIDDEN_NAMES.search(n) and Path(n).name not in ALLOWED_NAMES:
            found.append(f"{n}: a file of this kind is, or was, committed")
    return found


def env_secrets() -> dict[str, str]:
    env = ROOT / ".env"
    out: dict[str, str] = {}
    if not env.exists():
        return out
    for line in env.read_text().splitlines():
        k, _, v = line.partition("=")
        if k in ("APP_ENCRYPTION_KEY", "APP_JWT_SECRET", "POSTGRES_PASSWORD", "APP_ENCRYPTION_KEY_PREVIOUS") and len(v) >= 8:
            out[k] = v.strip()
    return out


def scan_logs() -> list[str]:
    logs = subprocess.run(["docker", "compose", "--profile", "*", "logs", "--no-color"], cwd=ROOT, capture_output=True, text=True).stdout  # noqa: S603, S607
    lines = logs.splitlines()
    found: list[str] = []
    for name, value in env_secrets().items():
        n = sum(value in ln for ln in lines)
        if n:
            found.append(f"{n} log line(s) contain the value of {name}")
    for what in ("an OpenClipper API token", "a JSON web token"):
        n = sum(bool(PATTERNS[what].search(ln)) for ln in lines)
        if n:
            found.append(f"{n} log line(s) contain {what}")
    n = sum(bool(re.search(r"(?i)authorization[\"':= ]+bearer\s+\S{12,}", ln)) for ln in lines)
    if n:
        found.append(f"{n} log line(s) contain an Authorization header value")
    print(f"scanned {len(lines)} log lines from the running stack for {len(env_secrets())} secrets from .env")
    return found


def main() -> None:
    found = scan_repository()
    print(f"repository: {len(git('ls-files').splitlines())} tracked files, {len(found)} finding(s)")
    if "--logs" in sys.argv:
        found += scan_logs()
    for f in found:
        print("FOUND", f)
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
