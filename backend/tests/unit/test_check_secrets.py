from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
spec = importlib.util.spec_from_file_location(
    "check_secrets", Path(__file__).resolve().parents[3] / "scripts" / "check_secrets.py"
)
assert spec and spec.loader
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)

SAMPLES = {
    "a private key": "-----BEGIN OPENSSH PRIVATE KEY-----",
    "an AWS access key": "key = AKIAABCDEFGHIJKLMNOP",
    "an API key (sk-...)": "OPENAI=sk-abcdefghijklmnopqrstuvwxyz123456",
    "a GitHub token": "ghp_" + "a" * 36,
    "a Slack token": "xoxb-1234567890-abcdefghij",
    "an OpenClipper API token": "Authorization: Bearer ocp_" + "A" * 43,
    "a JSON web token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
}


@pytest.mark.parametrize(("what", "sample"), SAMPLES.items())
def test_each_pattern_finds_a_real_looking_secret(what: str, sample: str) -> None:
    assert cs.PATTERNS[what].search(sample), what


@pytest.mark.parametrize(
    "benign",
    ["ocp_ is the prefix", "token = ocp_short", "skeleton-key-name", "ghp_ short", "eyJ not a jwt", "AKIA short"],
)
def test_ordinary_text_is_not_flagged(benign: str) -> None:
    assert not any(rx.search(benign) for rx in cs.PATTERNS.values())


def test_files_that_must_never_be_committed_are_recognised() -> None:
    for bad in (
        ".env",
        "deploy/.env",
        "server.pem",
        "keys/id_rsa",
        "cookies.txt",
        "cookies-youtube.txt",
        "data.sqlite3",
    ):
        assert cs.FORBIDDEN_NAMES.search(bad), bad
    for ok in ("README.md", "app/environment.py", "docs/envelope.md"):
        assert not cs.FORBIDDEN_NAMES.search(ok), ok
