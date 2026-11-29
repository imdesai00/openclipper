"""Tasks that run only in the worker-asr image."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from redis import Redis

from app.adapters.asr.faster_whisper import FasterWhisperEngine
from app.config import get_settings
from app.ports.asr import ASRError
from app.tasks.asr_heartbeat import beat_once
from app.tasks.celery_app import celery_app

DL_KEY = "asr:dl:{}"


@celery_app.task(name="asr.download_model")
def download_model(name: str) -> None:
    """Download a speech model, publishing progress where the admin UI reads it."""
    s = get_settings()
    r = Redis.from_url(s.redis_url)

    def put(status: str, percent: float, done: bool = False, error: str | None = None) -> None:
        body: dict[str, Any] = {"status": status, "percent": round(percent * 100), "done": done, "error": error}
        r.set(DL_KEY.format(name), json.dumps(body), ex=3600)

    try:
        engine = FasterWhisperEngine(s)
        engine.ensure_model(name, lambda p, m: put(m or "Downloading", p))
        beat_once(
            r, engine
        )  # the UI reads "which models exist" from this record; do not make it wait for the next beat
        put(f"Speech model {name} is ready", 1.0, done=True)
    except ASRError as exc:
        put("Failed", 0.0, done=True, error=exc.message)
    finally:
        r.close()


LIVE_RESULT_KEY = "live:asr:{}"


@celery_app.task(name="live.transcribe_window")
def transcribe_window(wav_path: str, model: str, result_key: str) -> None:
    """Recognise one window of a live stream. The result goes to a short-lived Redis key the live worker polls."""
    s = get_settings()
    r = Redis.from_url(s.redis_url)

    def put(body: dict[str, Any]) -> None:
        r.set(LIVE_RESULT_KEY.format(result_key), json.dumps(body), ex=600)

    try:
        data = FasterWhisperEngine(s).transcribe(
            Path(wav_path), model=model, language=None, vad=True, progress=lambda p, m: None, cancelled=lambda: False
        )
        put(
            {
                "ok": True,
                "segments": [
                    {"start_ms": round(g.start * 1000), "end_ms": round(g.end * 1000), "text": g.text}
                    for g in data.segments
                ],
            }
        )
    except ASRError as exc:
        # a silent window is normal for a stream; anything else is reported
        put({"ok": exc.code == "audio_too_short", "segments": [], "error": exc.message})
    finally:
        r.close()
