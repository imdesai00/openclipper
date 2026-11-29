"""Pure rules for live sessions (SPEC §6.J; D-100 to D-106): keys, who may publish or read, how the buffer is
indexed, which segments a cut needs, what to prune, what to transcribe next, and how a session's state moves.
No database, no processes, no clock of its own."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs

STATES = ("waiting", "live", "reconnecting", "ended", "failed")
ACTIVE = ("waiting", "live", "reconnecting")
KINDS = ("rtmp", "link")
SEGMENT_SECONDS = 6
TRANSCRIPT_WINDOW_MS = 30_000
MAX_CUT_MS = 30 * 60 * 1000  # one cut from a stream: half an hour at most
MIN_CUT_MS = 1_000
WORKER_USER = "liveworker"


# --- keys and who may do what
def new_secret() -> str:
    return secrets.token_urlsafe(24)


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def secret_matches(secret: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_secret(secret), stored_hash)


def worker_password(jwt_secret: str) -> str:
    """The password the live worker presents to MediaMTX to read streams. Derived, so the API and the worker agree
    without storing anything, and it cannot be computed without the server's secret."""
    return hmac.new(jwt_secret.encode(), b"openclipper-live-worker-read", hashlib.sha256).hexdigest()


def stream_path(session_id: str) -> str:
    return f"live/{session_id}"


def publish_url(host: str, session_id: str, secret: str) -> tuple[str, str]:
    """(server, stream key) as OBS wants them: the key is the session id and the secret as a query."""
    return f"rtmp://{host}/live", f"{session_id}?key={secret}"


@dataclass(frozen=True)
class AuthRequest:
    action: str
    path: str
    protocol: str
    user: str
    password: str
    query: str
    ip: str

    @classmethod
    def parse(cls, body: dict[str, Any]) -> AuthRequest:
        def g(k: str) -> str:
            return str(body.get(k) or "")

        return cls(g("action"), g("path"), g("protocol"), g("user"), g("password"), g("query"), g("ip"))

    def key(self) -> str:
        vals = parse_qs(self.query).get("key", [])
        return vals[0] if vals else ""


@dataclass(frozen=True)
class SessionView:
    id: str
    status: str
    secret_hash: str
    end_requested: bool


def authorise(req: AuthRequest, session: SessionView | None, worker_pw: str) -> tuple[bool, str]:
    """MediaMTX asks this for every publish and read. Default is no."""
    if req.action == "read":
        ok = req.user == WORKER_USER and hmac.compare_digest(req.password, worker_pw) and req.path.startswith("live/")
        return ok, "" if ok else "only the live worker may read streams"
    if req.action != "publish":
        return False, f"{req.action or 'that'} is not allowed"
    if req.protocol != "rtmp":
        return False, "publishing is only allowed over RTMP"
    if session is None or req.path != stream_path(session.id):
        return False, "no such session"
    if session.status not in ACTIVE or session.end_requested:
        return False, "this session has ended"
    if not req.key() or not secret_matches(req.key(), session.secret_hash):
        return False, "wrong stream key"
    return True, ""


def session_id_of(path: str) -> str | None:
    return path.removeprefix("live/") if path.startswith("live/") and "/" not in path.removeprefix("live/") else None


# --- state
def next_state(state: str, event: str, *, now_s: float = 0.0, deadline_s: float | None = None) -> str:
    """Events: publisher_up, publisher_down, tick (check the grace period), end_requested, fatal."""
    if state in ("ended", "failed"):
        return state
    if event == "fatal":
        return "failed"
    if event == "end_requested":
        return "ended"
    if event == "publisher_up":
        return "live"
    if event == "publisher_down":
        return "reconnecting" if state == "live" else state
    if event == "tick" and state == "reconnecting" and deadline_s is not None and now_s >= deadline_s:
        return "ended"
    return state


def budget_ok(active: int, limit: int) -> bool:
    return active < limit


# --- the buffer
@dataclass(frozen=True)
class Seg:
    name: str  # path relative to the session folder, e.g. "e000/seg-000012.ts"
    start_ms: int  # on the session's own timeline
    end_ms: int


def parse_segment_index(csv_text: str, epoch: int, epoch_offset_ms: int, known: set[str]) -> list[Seg]:
    """ffmpeg's `-segment_list ... csv`: `name,start_seconds,end_seconds` per finished segment; new names only."""
    out: list[Seg] = []
    for line in csv_text.splitlines():
        parts = line.strip().split(",")
        if len(parts) != 3 or not parts[0].endswith(".ts"):
            continue
        try:
            start, end = float(parts[1]), float(parts[2])
        except ValueError:
            continue
        name = f"e{epoch:03d}/{parts[0]}"
        if name in known or end <= start:
            continue
        out.append(Seg(name, epoch_offset_ms + round(start * 1000), epoch_offset_ms + round(end * 1000)))
    return out


@dataclass(frozen=True)
class CutPlan:
    names: list[str]
    trim_start_ms: int  # skip this much of the first file
    duration_ms: int
    start_ms: int
    end_ms: int
    gaps_ms: int  # total time inside the range that was not recorded (a reconnect)
    clamped: bool


class CutError(ValueError):
    """The range cannot be cut; the message says why in plain words."""


def plan_cut(segs: list[Seg], start_ms: int, end_ms: int) -> CutPlan:
    if not segs:
        raise CutError("Nothing has been recorded yet.")
    ordered = sorted(segs, key=lambda s: s.start_ms)
    first, last = ordered[0].start_ms, ordered[-1].end_ms
    clamped = False
    if start_ms < first:
        start_ms, clamped = first, True  # the start has scrolled out of the buffer: cut from where it begins
    if end_ms > last:
        end_ms, clamped = last, True
    if end_ms - start_ms < MIN_CUT_MS:
        raise CutError("That range is too short (at least one second) or is outside what is buffered.")
    if end_ms - start_ms > MAX_CUT_MS:
        raise CutError(f"A single cut can be at most {MAX_CUT_MS // 60000} minutes.")
    need = [s for s in ordered if s.end_ms > start_ms and s.start_ms < end_ms]
    if not need:
        raise CutError("None of the recording covers that range.")
    covered = sum(min(s.end_ms, end_ms) - max(s.start_ms, start_ms) for s in need)
    return CutPlan(
        names=[s.name for s in need],
        trim_start_ms=max(0, start_ms - need[0].start_ms),
        duration_ms=covered,
        start_ms=start_ms,
        end_ms=end_ms,
        gaps_ms=(end_ms - start_ms) - covered,
        clamped=clamped,
    )


def last_n(segs: list[Seg], seconds: int) -> tuple[int, int]:
    """The range for 'the last N seconds'."""
    if not segs:
        raise CutError("Nothing has been recorded yet.")
    end = max(s.end_ms for s in segs)
    return max(0, end - seconds * 1000), end


def prune_names(segs: list[Seg], window_ms: int) -> list[str]:
    """Segments that have scrolled out of the rolling window (measured back from the newest one)."""
    if not segs:
        return []
    newest = max(s.end_ms for s in segs)
    return [s.name for s in segs if s.end_ms < newest - window_ms]


@dataclass(frozen=True)
class TranscriptWindow:
    start_ms: int
    end_ms: int
    names: list[str]


def next_transcript_window(
    segs: list[Seg], done_until_ms: int, window_ms: int = TRANSCRIPT_WINDOW_MS
) -> TranscriptWindow | None:
    """The next block of finished audio to transcribe, or None while less than a full window is waiting. Whole
    segments only, so a window may run a little over `window_ms`; it never starts before what is already done."""
    fresh = sorted((s for s in segs if s.end_ms > done_until_ms), key=lambda s: s.start_ms)
    if not fresh:
        return None
    start = max(done_until_ms, fresh[0].start_ms)
    picked: list[Seg] = []
    for s in fresh:
        picked.append(s)
        if s.end_ms - start >= window_ms:
            return TranscriptWindow(start, s.end_ms, [p.name for p in picked])
    return None


def shift_words(words: list[dict[str, Any]], window_start_ms: int, lead_in_ms: int = 0) -> list[dict[str, Any]]:
    """Words from the speech service are relative to the window; put them on the session's timeline."""
    out = []
    for w in words:
        s = int(w["start_ms"]) + window_start_ms - lead_in_ms
        e = int(w["end_ms"]) + window_start_ms - lead_in_ms
        if e > s and str(w.get("text", "")).strip():
            out.append({"start_ms": max(0, s), "end_ms": e, "text": str(w["text"]).strip()})
    return out
