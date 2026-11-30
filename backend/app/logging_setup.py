"""Structured JSON logging with request correlation ids."""

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

# Things that must never reach a log line, whoever logs them: signed media links and other JSON web tokens, API
# tokens, bearer credentials, secret-looking query parameters (a WebSocket ticket, a link token) and passwords inside
# a URL. A log is read by more people than the app is, and a link that is still valid is a way into someone's files.
_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}"), "<redacted-token>"),
    (re.compile(r"\bocp_[\w-]{20,}"), "ocp_<redacted>"),
    (re.compile(r"(?i)\bbearer\s+[\w.~+/=-]{12,}"), "Bearer <redacted>"),
    (
        re.compile(
            r"(?i)([?&](?:ticket|t|token|access_token|key|api_key|secret|password|code|sig|signature)=)[^\s&\"'#]+"
        ),
        r"\1<redacted>",
    ),
    (re.compile(r"(?i)(://)[^/\s:@]+:[^/\s@]+@"), r"\1<redacted>@"),
]


def redact(text: str) -> str:
    for rx, repl in _REDACTIONS:
        text = rx.sub(repl, text)
    return text


class RedactFilter(logging.Filter):
    """For loggers that print through their own handlers (uvicorn): rewrite the record before anything formats it."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact(record.getMessage())
            record.args = None
        except Exception:  # a logging helper must never raise
            return True
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        rid = request_id_var.get()
        if rid:
            payload["request_id"] = rid
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    logging.getLogger("uvicorn.access").handlers[:] = [handler]
    for name in (
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
    ):  # their own handlers print the request line, query string and all
        lg = logging.getLogger(name)
        if not any(isinstance(f, RedactFilter) for f in lg.filters):
            lg.addFilter(RedactFilter())
