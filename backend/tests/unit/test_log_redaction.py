from __future__ import annotations

import json
import logging

import pytest

from app.logging_setup import JsonFormatter, RedactFilter, redact

pytestmark = pytest.mark.unit
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnopqrstuvwxyz0123456789"
TOKEN = "ocp_" + "A1b2C3d4" * 5


@pytest.mark.parametrize(
    ("raw", "must_not_contain"),
    [
        (f'"GET /api/v1/media/abc?t={JWT} HTTP/1.1" 206', JWT),
        (f'"GET /api/v1/media/abc?t={JWT}&dl=1&name=x.mp4 HTTP/1.1" 200', JWT),
        ('"WebSocket /ws/jobs?ticket=Zx9-secretTICKETvalue_123" [accepted]', "secretTICKETvalue"),
        (f"Authorization: Bearer {JWT}", JWT),
        (f"token is {TOKEN} ok", TOKEN),
        ("connecting to postgresql://openclipper:hunter2hunter2@postgres:5432/db", "hunter2hunter2"),
        ("GET /x?api_key=sk-abcdef123456&other=1", "sk-abcdef123456"),
    ],
)
def test_secrets_are_removed_from_log_text(raw: str, must_not_contain: str) -> None:
    out = redact(raw)
    assert must_not_contain not in out and "redacted" in out


def test_ordinary_lines_are_left_alone() -> None:
    for line in ('"GET /api/v1/projects?limit=20 HTTP/1.1" 200', "Task automation.tick succeeded in 0.07s", "uploading chunk 3 of 9",
                 "GET /api/v1/media/abc?dl=1&name=talk.mp4"):  # fmt: skip
        assert redact(line) == line


def test_the_json_formatter_redacts_the_message_and_the_traceback() -> None:
    try:
        raise RuntimeError(f"failed for ?t={JWT}")
    except RuntimeError:
        import sys

        rec = logging.LogRecord(
            "x", logging.ERROR, __file__, 1, "request ?ticket=%s done", ("abcDEF123456",), sys.exc_info()
        )
    out = json.loads(JsonFormatter().format(rec))
    assert "abcDEF123456" not in out["msg"] and JWT not in out["exc"]


def test_the_filter_rewrites_records_that_other_handlers_print() -> None:
    rec = logging.LogRecord(
        "uvicorn.error",
        logging.INFO,
        __file__,
        1,
        '"WebSocket /ws/jobs?ticket=%s" [accepted]',
        ("SECRETticketVALUE9",),
        None,
    )
    assert RedactFilter().filter(rec) is True
    assert "SECRETticketVALUE9" not in rec.getMessage() and rec.args is None
