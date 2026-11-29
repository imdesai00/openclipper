"""The live worker: one long-running asyncio process that records every active live session (D-102).

Per active session a `SessionRunner` ticks every couple of seconds: start or stop the recorder, read the segment
index into the database, move the session's state, prune the rolling window and feed finished audio to speech
recognition. State lives in the database; a restarted worker simply picks the sessions up again (a stretch it
missed becomes a gap, and the next stretch gets a new epoch folder)."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from redis.asyncio import Redis
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.media.ffmpeg import FfmpegError, run_ffmpeg
from app.adapters.sources import ytdlp
from app.config import Settings
from app.db.models import LiveSegment, LiveSession, LiveTranscriptSegment
from app.live.recorder import Recorder
from app.services import live_logic as ll
from app.services.live import HEARTBEAT
from app.services.transcripts import ASR_HEARTBEAT
from app.tasks.celery_app import celery_app

log = logging.getLogger("openclipper.live")
TICK_S = 2.0
WAITING_EXPIRY = timedelta(hours=6)
PRUNE_EVERY_S = 30.0
ASR_RESULT_KEY = "live:asr:{}"


def _now() -> datetime:
    return datetime.now(UTC)


def _ms_since(start: datetime) -> int:
    return max(0, int((_now() - start).total_seconds() * 1000))


class SessionRunner:
    def __init__(self, sid: uuid.UUID, settings: Settings, sm: async_sessionmaker[AsyncSession], redis: Redis) -> None:
        self.sid = sid
        self.s = settings
        self.sm = sm
        self.redis = redis
        self.dir = Path(settings.live_dir) / str(sid)
        self.rec: Recorder | None = None
        self.epoch_dir: Path | None = None
        self.epoch = -1
        self.epoch_offset_ms = 0
        self.known: set[str] = set()
        self.last_prune = 0.0
        self.asr_task: asyncio.Task[None] | None = None
        self.worker_pw = ll.worker_password(settings.jwt_secret.get_secret_value())
        self.done = False

    # --- one tick
    async def tick(self) -> None:
        async with self.sm() as db:
            row = await db.get(LiveSession, self.sid)
            if row is None or row.status in ("ended", "failed"):
                await self._stop_recorder()
                self.done = True
                return
            try:
                await self._step(db, row)
            except Exception as exc:  # one broken session must never stop the others
                log.exception("live session %s failed", self.sid)
                await self._stop_recorder()
                await self._finish(db, row, "failed", f"Recording stopped unexpectedly: {type(exc).__name__}")
                self.done = True
            await db.commit()

    async def _step(self, db: AsyncSession, row: LiveSession) -> None:
        if row.end_requested:
            await self._stop_recorder()
            await self._ingest(db, row)
            await self._finish(db, row, "ended", None)
            return
        if row.status == "waiting" and _now() - row.created_at > WAITING_EXPIRY:
            await self._finish(db, row, "ended", "Nobody started streaming within 6 hours.")
            return
        if self.rec is None:
            await self._maybe_start(db, row)
        else:
            await self._ingest(db, row)
            if not self.rec.running:
                await self._recorder_exited(db, row)
        if row.status == "reconnecting" and row.reconnect_deadline and _now() >= row.reconnect_deadline:
            await self._finish(db, row, "ended", "The stream did not come back in time.")
            return
        if row.status in ("live", "reconnecting"):
            await self._housekeeping(db, row)

    # --- starting and stopping the recording
    async def _stream_ready(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(f"{self.s.mediamtx_api_url}/v3/paths/get/{ll.stream_path(str(self.sid))}")
            return r.status_code == 200 and bool(r.json().get("ready"))
        except (httpx.HTTPError, ValueError):
            return False

    async def _maybe_start(self, db: AsyncSession, row: LiveSession) -> None:
        if row.kind == "rtmp" and not await self._stream_ready():
            if row.status == "live":  # we lost it between ticks (worker restart)
                row.status = ll.next_state("live", "publisher_down")
                row.reconnect_deadline = _now() + timedelta(seconds=self.s.live_reconnect_grace_seconds)
            return
        if row.started_at is None:
            row.started_at = _now()
            self.epoch = 0
            self.epoch_offset_ms = 0
        else:
            self.epoch = int(row.epoch) + 1
            self.epoch_offset_ms = _ms_since(row.started_at)
        self.epoch_dir = self.dir / f"e{self.epoch:03d}"
        if row.kind == "rtmp":
            url = f"{self.s.mediamtx_rtsp_url.replace('rtsp://', f'rtsp://{ll.WORKER_USER}:{self.worker_pw}@')}/{ll.stream_path(str(self.sid))}"
            self.rec = Recorder(["-rtsp_transport", "tcp", "-i", url], self.epoch_dir, secrets=(self.worker_pw,))
        else:
            assert row.origin_url
            self.rec = Recorder(
                ["-i", "pipe:0"],
                self.epoch_dir,
                feeder=ytdlp.live_command(row.origin_url, self.s.ytdlp_max_height),
                feeder_env=ytdlp.process_env(),
            )
        await self.rec.start()
        row.epoch = self.epoch
        row.status = ll.next_state(row.status, "publisher_up")
        row.reconnect_deadline = None
        row.last_seen_at = _now()
        self.known = set()

    async def _stop_recorder(self) -> None:
        if self.rec is not None:
            await self.rec.stop()

    async def _recorder_exited(self, db: AsyncSession, row: LiveSession) -> None:
        assert self.rec is not None
        await self.rec.stop()
        await self._ingest(db, row)
        err = self.rec.error_text()
        self.rec = None
        if row.kind == "link":
            n = int(
                (
                    await db.execute(select(LiveSegment.id).where(LiveSegment.session_id == row.id).limit(1))
                ).scalar_one_or_none()
                is not None
            )
            if n:
                await self._finish(db, row, "ended", "The stream ended.")
            else:
                code = ytdlp.classify_error(err)
                await self._finish(db, row, "failed", getattr(code, "message", None) or "Could not record this link.")
            return
        row.status = ll.next_state(row.status, "publisher_down")
        row.reconnect_deadline = _now() + timedelta(seconds=self.s.live_reconnect_grace_seconds)

    async def _finish(self, db: AsyncSession, row: LiveSession, status: str, note: str | None) -> None:
        self.rec = None
        row.status = status
        row.ended_at = _now()
        row.reconnect_deadline = None
        if status == "failed":
            row.error = note
        elif note:
            row.transcript_note = row.transcript_note or None
            row.error = note if note.startswith("Nobody") or "did not come back" in note else row.error
        self.done = True

    # --- the buffer
    async def _ingest(self, db: AsyncSession, row: LiveSession) -> None:
        if self.epoch_dir is None:
            return
        index = self.epoch_dir / "index.csv"
        if not index.exists():
            return
        text = await asyncio.to_thread(index.read_text, errors="replace")
        if not self.known:
            existing = (await db.execute(select(LiveSegment.name).where(LiveSegment.session_id == row.id))).scalars()
            self.known = set(existing)
        fresh = ll.parse_segment_index(text, self.epoch, self.epoch_offset_ms, self.known)
        for sg in fresh:
            size = 0
            try:
                size = (self.dir / sg.name).stat().st_size
            except OSError:
                continue  # listed but not readable yet; picked up on the next tick
            db.add(
                LiveSegment(session_id=row.id, name=sg.name, start_ms=sg.start_ms, end_ms=sg.end_ms, size_bytes=size)
            )
            self.known.add(sg.name)
            row.timeline_ms = max(int(row.timeline_ms), sg.end_ms)
            row.last_seen_at = _now()

    async def _segs(self, db: AsyncSession, row: LiveSession) -> list[ll.Seg]:
        rows = (await db.execute(select(LiveSegment).where(LiveSegment.session_id == row.id))).scalars()
        return [ll.Seg(r.name, int(r.start_ms), int(r.end_ms)) for r in rows]

    async def _housekeeping(self, db: AsyncSession, row: LiveSession) -> None:
        segs = await self._segs(db, row)
        if time.monotonic() - self.last_prune > PRUNE_EVERY_S:
            self.last_prune = time.monotonic()
            gone = ll.prune_names(segs, row.window_minutes * 60_000)
            if gone:
                await db.execute(
                    delete(LiveSegment).where(LiveSegment.session_id == row.id, LiveSegment.name.in_(gone))
                )
                for n in gone:
                    (self.dir / n).unlink(missing_ok=True)
                segs = [x for x in segs if x.name not in set(gone)]
        await self._transcribe(db, row, segs)

    # --- live transcript
    async def _transcribe(self, db: AsyncSession, row: LiveSession, segs: list[ll.Seg]) -> None:
        if self.asr_task is not None and not self.asr_task.done():
            return
        if not await self.redis.exists(ASR_HEARTBEAT):
            row.transcript_note = "Live transcript is off: the speech worker is not running."
            return
        row.transcript_note = None
        if segs:
            newest = max(x.end_ms for x in segs)
            if newest - max(int(row.transcript_until_ms), 0) > 4 * ll.TRANSCRIPT_WINDOW_MS:
                row.transcript_until_ms = newest - 2 * ll.TRANSCRIPT_WINDOW_MS  # cannot keep up: skip ahead
                row.transcript_note = "Transcript fell behind and skipped some speech."
        win = ll.next_transcript_window(segs, int(row.transcript_until_ms))
        if win is None:
            return
        self.asr_task = asyncio.create_task(self._run_window(row.id, win))

    async def _run_window(self, sid: uuid.UUID, win: ll.TranscriptWindow) -> None:
        wav = self.dir / f"asr-{win.start_ms}.wav"
        listing = self.dir / f"asr-{win.start_ms}.txt"
        key = f"{sid}:{win.start_ms}"
        try:
            listing.write_text("".join(f"file '{self.dir / n}'\n" for n in win.names))
            await asyncio.to_thread(
                run_ffmpeg,
                input_path=listing,
                input_args=["-f", "concat", "-safe", "0"],
                output_args=["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"],
                output_path=wav,
                duration_s=None,
                timeout_s=120,
            )
            celery_app.send_task("live.transcribe_window", args=[str(wav), self.s.live_asr_model, key], queue="asr")
            result: dict[str, object] | None = None
            for _ in range(240):  # up to 8 minutes
                raw = await self.redis.get(ASR_RESULT_KEY.format(key))
                if raw:
                    result = json.loads(raw)
                    break
                await asyncio.sleep(2)
            async with self.sm() as db:
                row = await db.get(LiveSession, sid)
                if row is None:
                    return
                if result is None or not result.get("ok"):
                    row.transcript_note = str(
                        (result or {}).get("error") or "The speech worker did not answer in time."
                    )
                else:
                    segs = result.get("segments") or []
                    assert isinstance(segs, list)
                    for g in segs:
                        db.add(
                            LiveTranscriptSegment(
                                session_id=sid,
                                start_ms=win.start_ms + int(g["start_ms"]),
                                end_ms=win.start_ms + int(g["end_ms"]),
                                text=str(g["text"]),
                            )
                        )
                row.transcript_until_ms = win.end_ms  # moved on even on failure, so one bad window cannot stall it
                await db.commit()
        except (FfmpegError, OSError):
            log.warning("live transcript window failed for %s", sid, exc_info=True)
            async with self.sm() as db:
                row = await db.get(LiveSession, sid)
                if row is not None:
                    row.transcript_until_ms = win.end_ms
                    await db.commit()
        finally:
            for f in (wav, listing):
                f.unlink(missing_ok=True)
            await self.redis.delete(ASR_RESULT_KEY.format(key))


class LiveWorker:
    def __init__(self, settings: Settings, sm: async_sessionmaker[AsyncSession], redis: Redis) -> None:
        self.s = settings
        self.sm = sm
        self.redis = redis
        self.runners: dict[uuid.UUID, SessionRunner] = {}
        self.stopping = False
        self.last_sweep = 0.0

    async def beat(self) -> None:
        await self.redis.set(HEARTBEAT, str(int(time.time())), ex=30)

    async def run_once(self) -> None:
        await self.beat()
        async with self.sm() as db:
            ids = set((await db.execute(select(LiveSession.id).where(LiveSession.status.in_(ll.ACTIVE)))).scalars())
        for sid in ids - self.runners.keys():
            self.runners[sid] = SessionRunner(sid, self.s, self.sm, self.redis)
        await asyncio.gather(*(r.tick() for r in list(self.runners.values())))
        for sid in [k for k, r in self.runners.items() if r.done or k not in ids]:
            del self.runners[sid]
        if time.monotonic() - self.last_sweep > 600:
            self.last_sweep = time.monotonic()
            await self.sweep()

    async def sweep(self) -> None:
        """Delete the buffer of sessions that ended long enough ago, and folders no session owns."""
        root = Path(self.s.live_dir)
        names = await asyncio.to_thread(lambda: [d for d in root.iterdir() if d.is_dir()] if root.is_dir() else [])
        cutoff = _now() - timedelta(hours=self.s.live_keep_after_end_hours)
        async with self.sm() as db:
            rows = {
                str(r.id): r
                for r in (
                    await db.execute(select(LiveSession).where(LiveSession.status.in_(("ended", "failed"))))
                ).scalars()
            }
            all_ids = {str(i) for i in (await db.execute(select(LiveSession.id))).scalars()}
            for d in names:
                r = rows.get(d.name)
                orphan = d.name not in all_ids and time.time() - d.stat().st_mtime > 3600
                expired = r is not None and (r.ended_at or _now()) < cutoff
                if orphan or expired:
                    await asyncio.to_thread(shutil.rmtree, d, True)
                    if r is not None:
                        await db.execute(delete(LiveSegment).where(LiveSegment.session_id == r.id))
            await db.commit()

    async def run(self) -> None:
        await self.sweep()
        while not self.stopping:
            try:
                await self.run_once()
            except Exception:
                log.exception("live worker tick failed")
            await asyncio.sleep(TICK_S)
        for r in self.runners.values():
            await r._stop_recorder()
