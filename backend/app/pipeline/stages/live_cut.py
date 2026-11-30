"""Stage: join the buffered segments of a live session into one MP4. It is the first stage of a video cut from a stream
(D-104); the usual checks, playable copy, waveform and thumbnail follow. Re-encodes, so the cut is frame accurate."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from app.adapters.media.ffmpeg import Cancelled, FfmpegError, run_ffmpeg
from app.config import Settings
from app.pipeline.types import OutputFile, StageContext, StageError, StageResult

NAME = re.compile(r"^e\d{3}/seg-\d{6}\.ts$")  # the only file names the buffer ever holds: no way to name another path
MAX_SEGMENTS = 600


def params(s: Settings, job_params: dict[str, object] | None = None) -> dict[str, object]:
    p = job_params or {}
    return {
        "v": 1,
        "session": p.get("session_id"),
        "names": p.get("names"),
        "trim_start_ms": p.get("trim_start_ms"),
        "duration_ms": p.get("duration_ms"),
    }


def run(ctx: StageContext) -> StageResult:
    p, s = ctx.job_params, ctx.settings
    if not p.get("cut"):
        raise StageError("not_a_cut", "This video has no recording to cut from.")
    try:
        session_id = str(uuid.UUID(str(p["session_id"])))
        names = [str(n) for n in p["names"]]
        trim_ms, dur_ms = int(p["trim_start_ms"]), int(p["duration_ms"])
    except (KeyError, ValueError, TypeError) as exc:
        raise StageError("bad_cut", "The cut request is damaged.") from exc
    if not names or len(names) > MAX_SEGMENTS or any(not NAME.match(n) for n in names) or dur_ms < 1 or trim_ms < 0:
        raise StageError("bad_cut", "The cut request is damaged.")
    base = Path(s.live_dir) / session_id
    files = [base / n for n in names]
    gone = [f for f in files if not f.is_file()]
    if gone:
        raise StageError(
            "buffer_gone",
            "Part of that range is no longer in the buffer: it scrolled out of the window, or the buffer was removed.",
        )
    listing = ctx.workdir / "segments.txt"
    listing.write_text("".join(f"file '{f}'\n" for f in files))
    out = ctx.workdir / "cut.mp4"
    args = [
        "-ss", f"{trim_ms / 1000:.3f}", "-t", f"{dur_ms / 1000:.3f}",
        "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", "-map_metadata", "-1",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
    ]  # fmt: skip
    try:
        run_ffmpeg(
            input_path=listing,
            input_args=["-f", "concat", "-safe", "0"],
            output_args=args,
            output_path=out,
            duration_s=dur_ms / 1000,
            timeout_s=s.ffmpeg_timeout_seconds,
            threads=s.ffmpeg_threads,
            on_progress=lambda pr: ctx.progress(pr, "Cutting from the stream"),
            cancelled=ctx.cancelled,
        )
    except Cancelled as exc:
        raise StageError("cancelled", "Cancelled") from exc
    except FfmpegError as exc:
        raise StageError("cut_failed", f"Could not cut the recording: {exc}") from exc
    if not out.is_file() or out.stat().st_size < 1000:
        raise StageError("cut_failed", "The cut produced no video.")
    return StageResult(
        outputs=[OutputFile(kind="original", path=out, mime="video/mp4", source_field="original_asset_id", ext="mp4")],
        source_updates={"original_filename": "live-cut.mp4", "size_bytes": out.stat().st_size},
    )
