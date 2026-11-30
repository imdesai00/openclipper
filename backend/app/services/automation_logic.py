"""Pure rules for automation: validating a rule, picking clips, and the guardrail verdicts. No database, no network,
no clock of its own (callers pass `now`), so every branch is unit-testable."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

# Canonical order. A rule may use a subset, but a step needs the ones it depends on.
STEPS = ("transcribe", "highlights", "clips", "metadata", "render")
NEEDS = {"clips": "highlights", "metadata": "clips", "render": "clips"}
SPENDING_STEPS = ("transcribe", "highlights", "metadata")  # the steps that can call a model
MODES = ("manual", "semi")  # DECISIONS D-073
PLATFORMS = ("generic", "youtube", "instagram")
MIN_EVERY_MINUTES = 15
MAX_EVERY_MINUTES = 7 * 24 * 60

DEFAULT_CONFIG: dict[str, Any] = {"max_clips": 3, "min_score": 0, "platforms": list(PLATFORMS)}


class RuleError(ValueError):
    """A rule the person wrote is not valid; the message says which part and why."""


def validate_rule(body: dict[str, Any]) -> dict[str, Any]:
    """Return the normalised pieces of a rule (name, mode, trigger, steps, config, limits) or raise RuleError."""
    name = str(body.get("name") or "").strip()
    if not 1 <= len(name) <= 120:
        raise RuleError("Give the rule a name of 1 to 120 characters.")
    mode = body.get("mode", "semi")
    if mode not in MODES:
        raise RuleError("Mode must be manual or semi (fully automatic needs publishing, which is not built yet).")

    trig = body.get("trigger") or {"type": "source_ready"}
    kind = trig.get("type")
    if kind == "source_ready":
        trigger: dict[str, Any] = {"type": "source_ready"}
    elif kind == "schedule":
        try:
            every = int(trig["every_minutes"])
        except (KeyError, TypeError, ValueError):
            raise RuleError("A schedule needs every_minutes, a whole number.") from None
        if not MIN_EVERY_MINUTES <= every <= MAX_EVERY_MINUTES:
            raise RuleError(f"A schedule must run every {MIN_EVERY_MINUTES} minutes to 7 days.")
        trigger = {"type": "schedule", "every_minutes": every}
    else:
        raise RuleError("The trigger must be source_ready or schedule.")

    raw_steps = body.get("steps") or list(STEPS)
    if (
        not isinstance(raw_steps, list)
        or any(s not in STEPS for s in raw_steps)
        or len(set(raw_steps)) != len(raw_steps)
    ):
        raise RuleError(f"Steps must be unique and from: {', '.join(STEPS)}.")
    steps = [s for s in STEPS if s in raw_steps]  # canonical order, whatever order was sent
    for step in steps:
        need = NEEDS.get(step)
        if need and need not in steps:
            raise RuleError(f"The {step} step needs the {need} step.")
    if not steps:
        raise RuleError("A rule needs at least one step.")

    cfg_in = body.get("config") or {}
    unknown = set(cfg_in) - set(DEFAULT_CONFIG)
    if unknown:
        raise RuleError(f"Unknown settings: {', '.join(sorted(unknown))}.")
    config = {**DEFAULT_CONFIG, **cfg_in}
    try:
        config["max_clips"] = int(config["max_clips"])
        config["min_score"] = int(config["min_score"])
    except (TypeError, ValueError):
        raise RuleError("max_clips and min_score must be whole numbers.") from None
    if not 1 <= config["max_clips"] <= 20:
        raise RuleError("max_clips must be 1 to 20.")
    if not 0 <= config["min_score"] <= 100:
        raise RuleError("min_score must be 0 to 100.")
    plats = config["platforms"]
    if not isinstance(plats, list) or not plats or any(p not in PLATFORMS for p in plats):
        raise RuleError(f"platforms must be a non-empty list from: {', '.join(PLATFORMS)}.")
    config["platforms"] = [p for p in PLATFORMS if p in plats]

    lim_in = body.get("limits") or {}
    if set(lim_in) - {"max_clips_per_day"}:
        raise RuleError("The only per-rule limit is max_clips_per_day (spend caps are global, set by an admin).")
    limits: dict[str, Any] = {"max_clips_per_day": None}
    if lim_in.get("max_clips_per_day") is not None:
        try:
            n = int(lim_in["max_clips_per_day"])
        except (TypeError, ValueError):
            raise RuleError("max_clips_per_day must be a whole number.") from None
        if n < 1:
            raise RuleError("max_clips_per_day must be at least 1 (turn the rule off to stop it).")
        limits["max_clips_per_day"] = n
    return {
        "name": name,
        "mode": mode,
        "trigger": trigger,
        "steps": steps,
        "config": config,
        "limits": limits,
        "include_existing": bool(body.get("include_existing", False)),
        "enabled": bool(body.get("enabled", False)),
    }


def next_step(steps: list[str], done: list[str]) -> str | None:
    for s in steps:
        if s not in done:
            return s
    return None


def schedule_due(every_minutes: int, last_fired: datetime | None, now: datetime) -> bool:
    return last_fired is None or now - last_fired >= timedelta(minutes=every_minutes)


def day_start(now: datetime) -> datetime:
    n = now.astimezone(UTC)
    return n.replace(hour=0, minute=0, second=0, microsecond=0)


def month_start(now: datetime) -> datetime:
    return day_start(now).replace(day=1)


@dataclass(frozen=True)
class Candidate:
    id: str
    start_ms: int
    end_ms: int
    score: float


def select_candidates(cands: list[Candidate], max_clips: int, min_score: int) -> list[Candidate]:
    """Best first, at least min_score, never two that overlap in time (the same moment twice is not two clips)."""
    chosen: list[Candidate] = []
    for c in sorted(cands, key=lambda c: (-c.score, c.start_ms)):
        if c.score < min_score or len(chosen) >= max_clips:
            continue
        if any(c.start_ms < k.end_ms and k.start_ms < c.end_ms for k in chosen):
            continue
        chosen.append(c)
    return chosen


def clips_allowed(limit: int | None, made_today: int, wanted: int) -> int:
    """How many of `wanted` clips the daily limit still lets through (0 = the limit is reached)."""
    if limit is None:
        return wanted
    return max(0, min(wanted, limit - made_today))


def money(value: Any) -> Decimal | None:
    """A cap as Decimal, None when unset. Raises RuleError for something that is not a non-negative amount."""
    if value in (None, ""):
        return None
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        raise RuleError("A spend cap must be an amount like 2.50.") from None
    if not d.is_finite() or d < 0:
        raise RuleError("A spend cap must be zero or more.")
    return d


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str = ""


def spend_verdict(
    *,
    day_total: Decimal,
    month_total: Decimal,
    max_day: Decimal | None,
    max_month: Decimal | None,
    unpriced_calls: int,
    unpriced_model: str | None = None,
) -> Verdict:
    """The hard stop (D-076). A call whose price is unknown cannot be counted, so with any cap set it stops the run."""
    if max_day is None and max_month is None:
        return Verdict(True)
    if unpriced_calls or unpriced_model:
        who = f" for {unpriced_model}" if unpriced_model else ""
        return Verdict(
            False,
            f"The price is unknown{who}, so it cannot be counted against your spend cap. "
            "Add a price for that model under AI, or remove the cap.",
        )
    if max_day is not None and day_total >= max_day:
        return Verdict(False, f"The daily AI spend cap is reached (${day_total:.4f} of ${max_day:.2f}).")
    if max_month is not None and month_total >= max_month:
        return Verdict(False, f"The monthly AI spend cap is reached (${month_total:.4f} of ${max_month:.2f}).")
    return Verdict(True)
