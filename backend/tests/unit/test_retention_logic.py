from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.db.models.media import ASSET_KINDS
from app.services import retention_logic as rl

pytestmark = pytest.mark.unit
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def test_every_asset_kind_is_covered_or_deliberately_left_alone() -> None:
    assert set(rl.KIND_OF_ASSET) <= set(ASSET_KINDS)
    assert set(ASSET_KINDS) - set(rl.KIND_OF_ASSET) == set()  # a new kind must be put in a policy kind on purpose
    assert set(rl.KIND_OF_ASSET.values()) <= set(rl.POLICY_KINDS)


def test_the_defaults_delete_nothing_and_carry_the_specs_numbers_as_suggestions() -> None:
    assert rl.DEFAULTS["enabled"] is False and rl.DEFAULTS["quota_bytes"] is None
    assert rl.DEFAULTS["ttl_days"] == {"temp": 1, "failed_job": 7, "source": 7, "clip": 30, "thumbnail": 30}
    assert rl.DEFAULTS["grace_days"] == 7


def test_a_policy_is_merged_over_the_current_one_and_checked() -> None:
    p = rl.validate_policy({"enabled": True, "ttl_days": {"clip": 60}, "quota_bytes": "1000000"})
    assert p["enabled"] is True and p["ttl_days"]["clip"] == 60 and p["ttl_days"]["source"] == 7  # others kept
    assert p["quota_bytes"] == 1_000_000
    never = rl.validate_policy({"ttl_days": {"source": None}}, p)
    assert never["ttl_days"]["source"] is None and never["ttl_days"]["clip"] == 60  # null = never expire
    assert rl.validate_policy({"quota_bytes": ""}, p)["quota_bytes"] is None  # empty = no limit
    assert rl.validate_policy({"grace_days": 0})["grace_days"] == 0  # straight to permanent is allowed, if asked for


@pytest.mark.parametrize(
    "body",
    [{"ttl_days": {"clip": 0}}, {"ttl_days": {"clip": -3}}, {"ttl_days": {"clip": "x"}}, {"ttl_days": {"video": 5}},
     {"ttl_days": {"clip": 99999}}, {"grace_days": -1}, {"quota_bytes": 0}, {"quota_bytes": "lots"}, {"colour": 1}],
)  # fmt: skip
def test_bad_policies_are_refused(body) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(rl.PolicyError):
        rl.validate_policy(body)


def test_a_project_overrides_only_the_kinds_it_sets() -> None:
    g = {"temp": 1, "failed_job": 7, "source": 7, "clip": 30, "thumbnail": None}
    assert rl.effective_ttls(g, {"clip": 90, "thumbnail": 5}) == {**g, "clip": 90, "thumbnail": 5}
    assert rl.effective_ttls(g, None) == g
    assert rl.effective_ttls(g, {"bogus": 1}) == g


def test_expiry_and_purge_timing() -> None:
    assert rl.expired(NOW - timedelta(days=7), 7, NOW) and not rl.expired(NOW - timedelta(days=6, hours=23), 7, NOW)
    assert not rl.expired(NOW - timedelta(days=9999), None, NOW)  # no TTL: never
    assert rl.purge_due(NOW - timedelta(days=7), 7, NOW) and not rl.purge_due(NOW - timedelta(days=6), 7, NOW)
    assert rl.purge_due(NOW, 0, NOW)


@pytest.mark.parametrize(("used", "quota", "level"), [(0, None, 0), (50, 100, 0), (79, 100, 0), (80, 100, 80), (94, 100, 80),
                                                       (95, 100, 95), (300, 100, 95), (5, 0, 0)])  # fmt: skip
def test_quota_warning_levels(used: int, quota: int | None, level: int) -> None:
    assert rl.quota_level(used, quota) == level


def test_orphans_never_include_young_or_unknown_age_files() -> None:
    old = (NOW - timedelta(days=3)).timestamp()
    young = (NOW - timedelta(hours=2)).timestamp()
    files = {"a/known.mp4": old, "b/stray-old.mp4": old, "c/stray-young.mp4": young, "d/stray-unknown.mp4": None}
    rows = {"a/known.mp4": "id-a", "e/gone.mp4": "id-e"}
    o = rl.find_orphans(files, rows, NOW)
    assert o.files_without_row == ["b/stray-old.mp4"]  # the young and the unknown are kept: they may be mid-write
    assert o.rows_without_file == ["id-e"]
