from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.services import automation_logic as al

pytestmark = pytest.mark.unit


def ok(**kw):  # type: ignore[no-untyped-def]
    return al.validate_rule({"name": "r", **kw})


def test_defaults_are_semi_source_ready_all_steps() -> None:
    r = ok()
    assert (r["mode"], r["trigger"], r["steps"], r["enabled"]) == (
        "semi",
        {"type": "source_ready"},
        list(al.STEPS),
        False,
    )
    assert r["config"] == {"max_clips": 3, "min_score": 0, "platforms": ["generic", "youtube", "instagram"]}
    assert r["limits"] == {"max_clips_per_day": None}


@pytest.mark.parametrize("mode", ["auto", "fully_automatic", "", None, 3])
def test_full_auto_is_not_offered(mode) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(al.RuleError, match="Mode"):
        ok(mode=mode)


def test_manual_mode_is_allowed() -> None:
    assert ok(mode="manual")["mode"] == "manual"


@pytest.mark.parametrize("name", ["", "   ", "x" * 121, None])
def test_name_required(name) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(al.RuleError, match="name"):
        al.validate_rule({"name": name})


def test_steps_are_ordered_and_dependencies_enforced() -> None:
    assert ok(steps=["render", "clips", "highlights"])["steps"] == ["highlights", "clips", "render"]
    for bad, msg in (
        (["clips"], "highlights"),
        (["highlights", "metadata"], "clips"),
        (["highlights", "render"], "clips"),
    ):
        with pytest.raises(al.RuleError, match=msg):
            ok(steps=bad)
    with pytest.raises(al.RuleError, match="unique"):
        ok(steps=["highlights", "highlights"])
    with pytest.raises(al.RuleError, match="unique"):
        ok(steps=["publish"])


def test_schedule_bounds() -> None:
    assert ok(trigger={"type": "schedule", "every_minutes": 60})["trigger"] == {"type": "schedule", "every_minutes": 60}
    for bad in (14, 7 * 24 * 60 + 1, "x", None):
        with pytest.raises(al.RuleError):
            ok(trigger={"type": "schedule", "every_minutes": bad})
    with pytest.raises(al.RuleError, match="trigger"):
        ok(trigger={"type": "live_ended"})


def test_config_validation() -> None:
    assert ok(config={"max_clips": 5, "min_score": 70, "platforms": ["youtube"]})["config"]["platforms"] == ["youtube"]
    for cfg in (
        {"max_clips": 0},
        {"max_clips": 21},
        {"min_score": -1},
        {"min_score": 101},
        {"platforms": []},
        {"platforms": ["tiktok"]},
        {"colour": 1},
    ):
        with pytest.raises(al.RuleError):
            ok(config=cfg)


def test_per_rule_limits() -> None:
    assert ok(limits={"max_clips_per_day": 4})["limits"]["max_clips_per_day"] == 4
    for bad in ({"max_clips_per_day": 0}, {"max_clips_per_day": "x"}, {"max_spend_day": 1}):
        with pytest.raises(al.RuleError):
            ok(limits=bad)


def test_select_candidates_best_first_threshold_overlap_and_count() -> None:
    c = [
        al.Candidate("a", 0, 10, 90),
        al.Candidate("b", 5, 15, 95),
        al.Candidate("c", 20, 30, 60),
        al.Candidate("d", 40, 50, 80),
    ]
    # b beats a (overlap), c is under the threshold
    assert [x.id for x in al.select_candidates(c, 5, 70)] == ["b", "d"]
    assert [x.id for x in al.select_candidates(c, 1, 0)] == ["b"]
    assert al.select_candidates([], 3, 0) == []
    assert [x.id for x in al.select_candidates([al.Candidate("x", 0, 5, 50), al.Candidate("y", 5, 9, 50)], 5, 0)] == [
        "x",
        "y",
    ]  # touching is not overlapping


def test_clips_allowed() -> None:
    assert al.clips_allowed(None, 99, 3) == 3
    assert al.clips_allowed(5, 3, 3) == 2
    assert al.clips_allowed(5, 5, 3) == 0
    assert al.clips_allowed(5, 9, 3) == 0  # more than the limit already made never goes negative


def test_schedule_due_and_periods() -> None:
    now = datetime(2026, 11, 27, 15, 30, tzinfo=UTC)
    assert al.schedule_due(60, None, now)
    assert not al.schedule_due(60, now - timedelta(minutes=59), now)
    assert al.schedule_due(60, now - timedelta(minutes=60), now)
    assert al.day_start(now) == datetime(2026, 11, 27, tzinfo=UTC)
    assert al.month_start(now) == datetime(2026, 11, 1, tzinfo=UTC)


def test_money() -> None:
    assert al.money(None) is None and al.money("") is None
    assert al.money("2.50") == Decimal("2.50") and al.money(0) == Decimal(0)
    for bad in ("abc", "-1", "NaN", "Infinity"):
        with pytest.raises(al.RuleError):
            al.money(bad)


def test_spend_verdict() -> None:
    d = Decimal
    base = {"day_total": d("0.5"), "month_total": d("3"), "unpriced_calls": 0}
    assert al.spend_verdict(**base, max_day=None, max_month=None).ok
    assert al.spend_verdict(**base, max_day=d(1), max_month=d(10)).ok
    day = al.spend_verdict(**base, max_day=d("0.5"), max_month=None)
    assert not day.ok and "daily" in day.reason  # reaching the cap stops (>=), it does not allow one more
    month = al.spend_verdict(**base, max_day=None, max_month=d(3))
    assert not month.ok and "monthly" in month.reason
    # unknown price + any cap = stop; with no cap it is allowed
    unk = al.spend_verdict(**{**base, "unpriced_calls": 2}, max_day=d(100), max_month=None)
    assert not unk.ok and "price is unknown" in unk.reason
    assert not al.spend_verdict(**base, max_day=d(100), max_month=None, unpriced_model="gpt-x").ok
    assert al.spend_verdict(**{**base, "unpriced_calls": 2}, max_day=None, max_month=None).ok
