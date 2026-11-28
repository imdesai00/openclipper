"""Pure rules for retention (SPEC §6.N, D-091 to D-094). No database, no storage, no clock of its own."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

# Which asset kinds each policy kind covers. `failed_job` is decided by the job that made the file, not its kind, and
# never covers an original: an upload stays even if its processing failed, so it can be retried.
KIND_OF_ASSET: dict[str, str] = {
    "audio_prep": "temp",
    "clip_analysis": "temp",
    "original": "source",
    "proxy": "source",
    "audio": "source",
    "waveform": "source",
    "scenes": "source",
    "clip_render": "clip",
    "clip_preview": "clip",
    "subtitle": "clip",
    "thumbnail": "thumbnail",
}
POLICY_KINDS = ("temp", "failed_job", "source", "clip", "thumbnail")
LABELS = {
    "temp": "Temporary working files",
    "failed_job": "Files left by failed or cancelled jobs",
    "source": "Source videos and what is made from them",
    "clip": "Rendered clips and previews",
    "thumbnail": "Thumbnails",
}
# SPEC §6.N's numbers, offered as suggestions. Retention is OFF until an admin switches it on (D-091).
SUGGESTED_DAYS = {"temp": 1, "failed_job": 7, "source": 7, "clip": 30, "thumbnail": 30}
MAX_DAYS = 3650
DEFAULT_GRACE_DAYS = 7
ORPHAN_MIN_AGE = timedelta(hours=24)  # a file this young may still be being written; never swept
WARN_LEVELS = (80, 95)

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "grace_days": DEFAULT_GRACE_DAYS,
    "ttl_days": dict(SUGGESTED_DAYS),
    "quota_bytes": None,
}


class PolicyError(ValueError):
    """The policy a person typed is not valid; the message says which part and why."""


def validate_policy(body: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merge `body` over `current` and check it. A TTL of null means "never expire this kind"."""
    cur = {**DEFAULTS, **(current or {})}
    out: dict[str, Any] = {**cur, "ttl_days": {**cur["ttl_days"]}}
    unknown = set(body) - set(DEFAULTS)
    if unknown:
        raise PolicyError(f"Unknown settings: {', '.join(sorted(unknown))}.")
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if "grace_days" in body:
        out["grace_days"] = _days(body["grace_days"], "The trash period", low=0)
    if "ttl_days" in body:
        bad = set(body["ttl_days"]) - set(POLICY_KINDS)
        if bad:
            raise PolicyError(f"Unknown kinds: {', '.join(sorted(bad))}.")
        for k, v in body["ttl_days"].items():
            out["ttl_days"][k] = None if v is None else _days(v, LABELS[k], low=1)
    if "quota_bytes" in body:
        q = body["quota_bytes"]
        if q is None or q == "":
            out["quota_bytes"] = None
        else:
            try:
                n = int(q)
            except (TypeError, ValueError):
                raise PolicyError("The storage limit must be a whole number of bytes.") from None
            if n < 1:
                raise PolicyError("The storage limit must be more than zero (leave it empty for no limit).")
            out["quota_bytes"] = n
    return out


def _days(v: Any, what: str, *, low: int) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise PolicyError(f"{what} must be a whole number of days.") from None
    if not low <= n <= MAX_DAYS:
        raise PolicyError(f"{what} must be {low} to {MAX_DAYS} days.")
    return n


def effective_ttls(global_ttls: dict[str, int | None], override: dict[str, int] | None) -> dict[str, int | None]:
    """A project's own value wins for the kinds it sets; everything else follows the global policy."""
    out = {k: global_ttls.get(k) for k in POLICY_KINDS}
    out.update({k: v for k, v in (override or {}).items() if k in POLICY_KINDS})
    return out


def expired(created: datetime, ttl_days: int | None, now: datetime) -> bool:
    return ttl_days is not None and now - created >= timedelta(days=ttl_days)


def purge_due(deleted_at: datetime, grace_days: int, now: datetime) -> bool:
    return now - deleted_at >= timedelta(days=grace_days)


def quota_level(used: int, quota: int | None) -> int:
    """0 = fine, 80 = at least 80% used, 95 = at least 95% used (SPEC: warnings at 80% and 95%)."""
    if not quota:
        return 0
    pct = used * 100 / quota
    return max((lvl for lvl in WARN_LEVELS if pct >= lvl), default=0)


@dataclass(frozen=True)
class Orphans:
    files_without_row: list[str]
    rows_without_file: list[str]


def find_orphans(files: dict[str, float | None], rows: dict[str, str], now: datetime) -> Orphans:
    """`files`: storage key -> modified time (epoch seconds, None if unknown). `rows`: storage key -> asset id.
    A file with no row is an orphan only if it is old enough that nothing can still be writing it (an unknown age
    counts as too young: when in doubt, keep)."""
    cutoff = (now - ORPHAN_MIN_AGE).timestamp()
    stray = sorted(k for k, m in files.items() if k not in rows and m is not None and m <= cutoff)
    missing = sorted(a for k, a in rows.items() if k not in files)
    return Orphans(stray, missing)
