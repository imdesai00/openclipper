from __future__ import annotations

import pytest

from app.services import live_logic as ll

pytestmark = pytest.mark.unit
SID = "01a22000-0000-7000-8000-000000000001"


def view(**kw):  # type: ignore[no-untyped-def]
    base = {"id": SID, "status": "waiting", "secret_hash": ll.hash_secret("S3CRET"), "end_requested": False}
    return ll.SessionView(**{**base, **kw})


def req(**kw):  # type: ignore[no-untyped-def]
    base = {
        "action": "publish",
        "path": f"live/{SID}",
        "protocol": "rtmp",
        "user": "",
        "password": "",
        "query": "key=S3CRET",
        "ip": "1.2.3.4",
    }
    return ll.AuthRequest.parse({**base, **kw})


# --- keys and authorisation
def test_secrets_are_random_hashed_and_compared_safely() -> None:
    a, b = ll.new_secret(), ll.new_secret()
    assert a != b and len(a) >= 30
    assert ll.secret_matches(a, ll.hash_secret(a)) and not ll.secret_matches(b, ll.hash_secret(a))
    assert a not in ll.hash_secret(a)


def test_the_workers_password_depends_on_the_server_secret() -> None:
    assert ll.worker_password("x" * 48) == ll.worker_password("x" * 48)
    assert ll.worker_password("x" * 48) != ll.worker_password("y" * 48)


def test_obs_gets_a_server_and_a_stream_key() -> None:
    server, key = ll.publish_url("example.org:1935", SID, "S3CRET")
    assert server == "rtmp://example.org:1935/live" and key == f"{SID}?key=S3CRET"


@pytest.mark.parametrize(
    ("r", "s", "ok"),
    [
        (req(), view(), True),
        (req(), view(status="live"), True),
        (req(), view(status="reconnecting"), True),  # the same key works again after a drop
        (req(query="key=WRONG"), view(), False),
        (req(query=""), view(), False),
        (req(query="other=S3CRET"), view(), False),
        (req(), view(status="ended"), False),
        (req(), view(status="failed"), False),
        (req(), view(end_requested=True), False),
        (req(), None, False),
        (req(path="live/someone-else"), view(), False),
        (req(path=f"other/{SID}"), view(), False),
        (req(protocol="rtsp"), view(), False),
        (req(protocol="webrtc"), view(), False),
        (req(action="playback"), view(), False),
        (req(action="api"), view(), False),
        (req(action=""), view(), False),
    ],
)  # fmt: skip
def test_who_may_publish(r, s, ok) -> None:  # type: ignore[no-untyped-def]
    assert ll.authorise(r, s, "pw")[0] is ok


def test_only_the_worker_may_read() -> None:
    pw = ll.worker_password("j" * 48)
    good = req(action="read", protocol="rtsp", user=ll.WORKER_USER, password=pw, query="")
    assert ll.authorise(good, None, pw)[0] is True
    for bad in (req(action="read", user=ll.WORKER_USER, password="nope"), req(action="read", user="someone", password=pw),
                req(action="read", user="", password=""), req(action="read", user=ll.WORKER_USER, password=pw, path="other/x")):  # fmt: skip
        assert ll.authorise(bad, None, pw)[0] is False


def test_the_path_names_its_session() -> None:
    assert ll.session_id_of(f"live/{SID}") == SID
    assert ll.session_id_of("live/a/b") is None and ll.session_id_of("other/x") is None


# --- state
def test_a_session_moves_through_its_states() -> None:
    s = "waiting"
    s = ll.next_state(s, "publisher_up")
    assert s == "live"
    assert ll.next_state(s, "publisher_down") == "reconnecting"
    assert ll.next_state("reconnecting", "publisher_up") == "live"  # back within the grace period
    assert ll.next_state("reconnecting", "tick", now_s=59, deadline_s=60) == "reconnecting"
    assert ll.next_state("reconnecting", "tick", now_s=60, deadline_s=60) == "ended"
    assert ll.next_state("waiting", "publisher_down") == "waiting"  # nothing was live yet
    assert ll.next_state("live", "end_requested") == "ended"
    assert ll.next_state("live", "fatal") == "failed"


@pytest.mark.parametrize("final", ["ended", "failed"])
def test_a_finished_session_stays_finished(final: str) -> None:
    for ev in ("publisher_up", "publisher_down", "tick", "end_requested", "fatal"):
        assert ll.next_state(final, ev, now_s=999, deadline_s=1) == final


def test_the_session_budget() -> None:
    assert ll.budget_ok(0, 2) and ll.budget_ok(1, 2) and not ll.budget_ok(2, 2) and not ll.budget_ok(5, 2)
    assert not ll.budget_ok(0, 0)


# --- the buffer
CSV = "seg-000000.ts,0.000000,7.958833\nseg-000001.ts,7.958833,13.958822\nseg-000002.ts,13.958822,19.958822\n"


def test_the_segment_index_is_read_with_the_real_times() -> None:
    segs = ll.parse_segment_index(CSV, epoch=0, epoch_offset_ms=0, known=set())
    assert [(s.name, s.start_ms, s.end_ms) for s in segs] == [
        ("e000/seg-000000.ts", 0, 7959),
        ("e000/seg-000001.ts", 7959, 13959),
        ("e000/seg-000002.ts", 13959, 19959),
    ]
    again = ll.parse_segment_index(CSV, 0, 0, known={s.name for s in segs[:2]})
    assert [s.name for s in again] == ["e000/seg-000002.ts"]  # only what is new


def test_a_later_epoch_sits_after_the_gap_on_the_timeline() -> None:
    segs = ll.parse_segment_index("seg-000000.ts,0.0,6.0\n", epoch=1, epoch_offset_ms=30_000, known=set())
    assert segs[0].name == "e001/seg-000000.ts" and (segs[0].start_ms, segs[0].end_ms) == (30_000, 36_000)


@pytest.mark.parametrize(
    "bad",
    ["", "garbage", "seg-000000.ts,x,y", "seg-000000.ts,5,5", "seg-000000.ts,6,5", "seg-1.ts,1\n", "notes.txt,0,1"],
)
def test_a_damaged_index_yields_nothing_rather_than_crashing(bad: str) -> None:
    assert ll.parse_segment_index(bad, 0, 0, set()) == []


def seglist(n: int = 10, length: int = 6000, gap_after: int | None = None, gap: int = 20_000) -> list[ll.Seg]:
    out, t = [], 0
    for i in range(n):
        out.append(ll.Seg(f"e000/seg-{i:06d}.ts", t, t + length))
        t += length + (gap if gap_after == i else 0)
    return out


def test_a_cut_names_the_segments_it_needs_and_where_to_start_inside_the_first() -> None:
    p = ll.plan_cut(seglist(), 14_000, 31_000)
    assert p.names == ["e000/seg-000002.ts", "e000/seg-000003.ts", "e000/seg-000004.ts", "e000/seg-000005.ts"]
    assert p.trim_start_ms == 2_000 and p.duration_ms == 17_000 and p.gaps_ms == 0 and not p.clamped


def test_a_range_that_starts_before_the_buffer_is_cut_from_where_it_begins() -> None:
    p = ll.plan_cut(seglist(), -5_000, 12_000)
    assert p.start_ms == 0 and p.clamped and p.names[0] == "e000/seg-000000.ts"
    q = ll.plan_cut(seglist(), 50_000, 999_000)
    assert q.end_ms == 60_000 and q.clamped


def test_a_gap_from_a_reconnect_is_reported_not_hidden() -> None:
    p = ll.plan_cut(seglist(gap_after=2), 0, 60_000 + 20_000)
    assert p.gaps_ms == 20_000 and p.duration_ms == 60_000


@pytest.mark.parametrize(
    ("a", "b", "word"),
    [(10_000, 10_400, "too short"), (0, 31 * 60_000, "30"), (900_000, 950_000, "short|outside|covers")],
)
def test_impossible_cuts_say_why(a: int, b: int, word: str) -> None:
    import re

    with pytest.raises(ll.CutError) as e:
        ll.plan_cut(seglist(n=400), a, b) if b - a > 60_000 else ll.plan_cut(seglist(), a, b)
    assert re.search(word, str(e.value))
    with pytest.raises(ll.CutError, match="Nothing has been recorded"):
        ll.plan_cut([], 0, 5000)


def test_the_last_n_seconds() -> None:
    assert ll.last_n(seglist(), 20) == (40_000, 60_000)
    assert ll.last_n(seglist(), 9999) == (0, 60_000)
    with pytest.raises(ll.CutError):
        ll.last_n([], 10)


def test_only_segments_older_than_the_window_are_pruned() -> None:
    segs = seglist(n=20)  # 120 s
    assert ll.prune_names(segs, 60_000) == [
        f"e000/seg-{i:06d}.ts" for i in range(0, 9)
    ]  # segment 9 ends at exactly 60 s: kept
    assert ll.prune_names(segs, 10_000_000) == [] and ll.prune_names([], 60_000) == []


def test_the_next_transcript_window() -> None:
    segs = seglist(n=10)  # 6 s each
    w = ll.next_transcript_window(segs, 0)
    assert (w.start_ms, w.end_ms) == (0, 30_000) and len(w.names) == 5  # type: ignore[union-attr]
    w2 = ll.next_transcript_window(segs, 30_000)
    assert (w2.start_ms, w2.end_ms) == (30_000, 60_000)  # type: ignore[union-attr]
    assert ll.next_transcript_window(segs, 60_000) is None  # nothing new
    assert ll.next_transcript_window(seglist(n=3), 0) is None  # less than a full window: wait
    assert ll.next_transcript_window([], 0) is None


def test_words_are_put_on_the_sessions_timeline_and_junk_is_dropped() -> None:
    out = ll.shift_words(
        [
            {"start_ms": 100, "end_ms": 900, "text": " hello "},
            {"start_ms": 900, "end_ms": 900, "text": "zero"},
            {"start_ms": 1000, "end_ms": 1500, "text": "  "},
        ],
        30_000,
    )
    assert out == [{"start_ms": 30_100, "end_ms": 30_900, "text": "hello"}]
