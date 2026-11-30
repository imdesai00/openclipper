#!/usr/bin/env python3
"""Generate the parts of the documentation that must match the code: the configuration reference and the API schema.

    backend/.venv/bin/python scripts/gen_docs.py

Writes docs/CONFIGURATION.md (every environment variable the backend reads, with its default) and docs/openapi.json (the
API as the running code describes it). Both are regenerated, never edited by hand."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
# Only to be able to import the settings class: nothing here is used or stored.
os.environ.update(DATABASE_URL="postgresql+asyncpg://x:x@localhost/x", REDIS_URL="redis://localhost/0",
                  APP_ENCRYPTION_KEY="a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=", APP_JWT_SECRET="j" * 48)

from pydantic import SecretStr  # noqa: E402
from pydantic_core import PydanticUndefined  # noqa: E402

from app.config import Settings  # noqa: E402


NOTES = {
    "ACCESS_TOKEN_TTL_SECONDS": "How long a sign-in token lasts before it is renewed silently. Short on purpose.",
    "API_RATE_LIMIT_PER_MINUTE": "Requests per minute per IP address across the whole API. Over it the answer is HTTP 429.",
    "API_TOKEN_RATE_LIMIT_PER_MINUTE": "Requests per minute for each API token (what Claude / the MCP server uses).",
    "APP_ENCRYPTION_KEY": "32 random bytes, base64. Encrypts stored AI provider keys and the webhook address. If you lose it, those cannot be read again. `make env` makes it.",
    "APP_ENCRYPTION_KEY_PREVIOUS": "Comma-separated older keys, for rotating: new data uses the current key, old data still opens.",
    "APP_ENV": "development, production or test. Leave as production.",
    "APP_JWT_SECRET": "Signs sign-in tokens and media links. 48 or more random characters.",
    "ASR_DENOISE": "Reduce background noise before speech recognition (slower).",
    "ASR_LOUDNORM": "Even out the volume of the audio before speech recognition.",
    "ASR_VAD": "Skip silence before speech recognition (voice activity detection).",
    "COOKIE_SECURE": "true when OpenClipper is served over HTTPS (also turns on the HSTS header). false for plain http://localhost or a LAN address.",
    "CORS_ORIGINS": "Websites allowed to call the API from a browser, comma separated. Leave empty: the app is served from the same address.",
    "DATABASE_URL": "PostgreSQL connection string. Compose builds it from the POSTGRES_* values.",
    "DIRECT_URL_ALLOW_PRIVATE": "Let link downloads and the notification webhook reach private network addresses. Off blocks them (protection against server-side request forgery). Turn on only if you need it, e.g. a private ntfy server.",
    "DIRECT_URL_MAX_BYTES": "Largest file a direct link download may fetch.",
    "DIRECT_URL_TIMEOUT_SECONDS": "Longest a direct link download may take.",
    "ENABLE_API_DOCS": "Serve the interactive API pages at /api/docs. Keep false on anything reachable from the internet.",
    "FFMPEG_THREADS": "Threads per ffmpeg process. 0 lets ffmpeg decide.",
    "FFMPEG_TIMEOUT_SECONDS": "Longest any single ffmpeg run may take before it is stopped.",
    "INVITE_TTL_SECONDS": "How long an invitation link works.",
    "LLM_BACKOFF_BASE_SECONDS": "First wait before retrying a failed AI model call; it grows with each retry.",
    "LLM_BREAKER_COOLDOWN_SECONDS": "After repeated failures a model is skipped for this long.",
    "LLM_BREAKER_THRESHOLD": "How many failures in a row put a model in that cool-down.",
    "LLM_MAX_ATTEMPTS": "Attempts per AI model call (1 to 6).",
    "LOGIN_RATE_LIMIT_PER_EMAIL": "Sign-in attempts per account within the window. Over it: HTTP 429.",
    "LOGIN_RATE_LIMIT_PER_IP": "Sign-in attempts per IP address within the window.",
    "LOGIN_RATE_WINDOW_SECONDS": "The window those two limits count in.",
    "LOG_LEVEL": "DEBUG, INFO, WARNING or ERROR.",
    "MAX_UPLOAD_BYTES": "Largest file a person may upload (default 20 GiB).",
    "MEDIA_URL_TTL_SECONDS": "How long a signed link to a video or image works.",
    "OLLAMA_BASE_URL": "Where the included Ollama is. Change only to use an Ollama running elsewhere.",
    "PROXY_CRF": "Quality of the browser-playable copy (lower is better and bigger).",
    "PROXY_HEIGHT": "Height in pixels of the browser-playable copy used for editing.",
    "PROXY_PRESET": "ffmpeg speed/size trade-off for that copy.",
    "REDIS_URL": "Queue and cache (Valkey). Compose sets it.",
    "REFRESH_TOKEN_TTL_SECONDS": "How long someone stays signed in without using the app.",
    "S3_ACCESS_KEY": "For STORAGE_BACKEND=s3 only.",
    "S3_BUCKET": "For STORAGE_BACKEND=s3 only.",
    "S3_ENDPOINT_URL": "For STORAGE_BACKEND=s3 only (any S3-compatible server).",
    "S3_REGION": "For STORAGE_BACKEND=s3 only.",
    "S3_SECRET_KEY": "For STORAGE_BACKEND=s3 only.",
    "SCENE_THRESHOLD": "Sensitivity of scene-cut detection, 0 to 1. Lower finds more cuts.",
    "SCRATCH_DIR": "Working space for processing. Not backed up.",
    "STORAGE_BACKEND": "local (a folder in the data volume) or s3.",
    "STORAGE_LOCAL_ROOT": "Where media files are kept when STORAGE_BACKEND=local. This is what a backup copies.",
    "UPLOAD_MAX_CHUNK_BYTES": "Largest single piece of an upload. Must not exceed the web server's body limit.",
    "UPLOAD_STAGING_DIR": "Where unfinished uploads wait.",
    "UPLOAD_TTL_SECONDS": "How long an unfinished upload may wait before it is thrown away.",
    "WHISPER_CACHE_DIR": "Where downloaded speech models are kept.",
    "WHISPER_COMPUTE_TYPE": "Numeric precision for speech recognition. auto picks one for your hardware.",
    "WHISPER_CPU_THREADS": "CPU threads for speech recognition. 0 lets the library decide.",
    "WHISPER_DEVICE": "auto, cpu or cuda. A GPU is never required.",
    "WHISPER_MODEL": "Default speech model (tiny, base, small, ...). Bigger is more accurate and slower.",
    "YTDLP_MAX_HEIGHT": "Largest video height a YouTube link download fetches.",
    "YTDLP_TIMEOUT_SECONDS": "Longest a YouTube link download may take.",
}


def config_rows() -> list[tuple[str, str, str, str]]:
    rows = []
    for name, f in Settings.model_fields.items():
        env = (f.alias or name.upper())
        required = f.default is PydanticUndefined and f.default_factory is None
        ann = str(f.annotation).replace("typing.", "").replace("<class '", "").replace("'>", "")
        secret = "SecretStr" in ann or isinstance(f.default, SecretStr)
        if required:
            default = "**required**"
        elif f.default_factory is not None:
            default = "(computed)"
        elif secret:
            default = "(none)"
        else:
            default = f"`{f.default}`" if f.default not in (None, "") else "(none)"
        kind = "secret" if secret else ann.replace("str | None", "text").replace("int", "number").replace("float", "number")
        rows.append((env, kind, default, NOTES.get(env, f.description or "")))
    return sorted(rows)


def main() -> None:
    out = ["# Configuration reference", "",
           "Generated from `backend/app/config.py` by `scripts/gen_docs.py`: do not edit by hand. Set these in `.env` (copy",
           "`.env.example`; `make env` generates the secrets). A variable not set keeps its default.", "",
           "| Variable | Type | Default | Notes |", "|---|---|---|---|"]
    for env, kind, default, desc in config_rows():
        out.append(f"| `{env}` | {kind} | {default} | {desc} |")
    out += ["", "Secrets (`APP_ENCRYPTION_KEY`, `APP_JWT_SECRET`, `POSTGRES_PASSWORD`) must be long and random; `make env` makes them.",
            "The app refuses to start without `APP_ENCRYPTION_KEY`.", ""]
    (ROOT / "docs/CONFIGURATION.md").write_text("\n".join(out))
    from app.main import create_app
    from app.config import get_settings

    app = create_app(get_settings())
    (ROOT / "docs/openapi.json").write_text(json.dumps(app.openapi(), indent=1, sort_keys=True) + "\n")
    print("wrote docs/CONFIGURATION.md and docs/openapi.json")


if __name__ == "__main__":
    main()
