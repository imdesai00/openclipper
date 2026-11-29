"""One recording process for one stretch of a live session: ffmpeg cutting the stream into 6-second MPEG-TS files and
listing each finished one in an index. For link sessions yt-dlp feeds ffmpeg through an OS pipe (no shell)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
from collections import deque
from pathlib import Path

from app.services.live_logic import SEGMENT_SECONDS


def ffmpeg_cmd(source: list[str], out_dir: Path) -> list[str]:
    return [
        "ffmpeg", "-hide_banner", "-nostdin", "-v", "error",
        *source,
        "-c", "copy",
        "-f", "segment", "-segment_time", str(SEGMENT_SECONDS), "-segment_format", "mpegts",
        "-reset_timestamps", "1",
        "-segment_list", str(out_dir / "index.csv"), "-segment_list_type", "csv", "-segment_list_flags", "live",
        str(out_dir / "seg-%06d.ts"),
    ]  # fmt: skip


class Recorder:
    def __init__(self, source: list[str], out_dir: Path, *, feeder: list[str] | None = None,
                 feeder_env: dict[str, str] | None = None, secrets: tuple[str, ...] = ()) -> None:  # fmt: skip
        self.source = source
        self.out_dir = out_dir
        self.feeder = feeder
        self.feeder_env = feeder_env
        self.secrets = secrets
        self.ff: asyncio.subprocess.Process | None = None
        self.feed: asyncio.subprocess.Process | None = None
        self.tail: deque[str] = deque(maxlen=30)
        self._drains: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        cmd = ffmpeg_cmd(self.source, self.out_dir)
        if self.feeder:
            r, w = os.pipe()
            try:
                self.feed = await asyncio.create_subprocess_exec(
                    *self.feeder, stdout=w, stderr=asyncio.subprocess.PIPE, stdin=asyncio.subprocess.DEVNULL,
                    env=self.feeder_env,
                )  # fmt: skip
                self.ff = await asyncio.create_subprocess_exec(
                    *cmd, stdin=r, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
                )
            finally:
                os.close(r)
                os.close(w)
            self._drains.append(asyncio.create_task(self._drain(self.feed, "yt-dlp")))
        else:
            self.ff = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        self._drains.append(asyncio.create_task(self._drain(self.ff, "ffmpeg")))

    async def _drain(self, proc: asyncio.subprocess.Process, who: str) -> None:
        assert proc.stderr
        async for raw in proc.stderr:
            line = raw.decode(errors="replace").rstrip()
            for s in self.secrets:
                line = line.replace(s, "***")
            self.tail.append(f"{who}: {line}")

    @property
    def running(self) -> bool:
        return self.ff is not None and self.ff.returncode is None

    def error_text(self) -> str:
        return "\n".join(self.tail)

    async def stop(self) -> None:
        """Interrupt ffmpeg so it closes the last file and writes its index entry, then clean up."""
        for proc, sig in ((self.feed, signal.SIGTERM), (self.ff, signal.SIGINT)):
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.send_signal(sig)
        for proc in (self.ff, self.feed):
            if proc is None:
                continue
            try:
                await asyncio.wait_for(proc.wait(), 10)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        for t in self._drains:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(t, 3)
