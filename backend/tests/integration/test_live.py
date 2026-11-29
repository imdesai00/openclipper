"""Live sessions against the real thing: a MediaMTX container, ffmpeg pushing RTMP the way OBS does, the real live
worker recording it, the real API on a TCP port, and a real Celery worker cutting clips. What this does NOT cover:
OBS itself (ffmpeg is the stand-in) and YouTube (no real YouTube live stream is touched; see the SKIPPED test)."""

# ruff: noqa: ASYNC220, ASYNC221, ASYNC210
from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import threading
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from redis.asyncio import Redis

from app.config import get_settings
from app.db.session import make_engine, make_sessionmaker
from app.live.worker import LiveWorker
from tests.conftest import REDIS_URL, make_settings
from tests.helpers import API, make_project, setup_admin, wait_source

pytestmark = pytest.mark.integration
IMAGE = "bluenviron/mediamtx:1.21.4"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _docker_ok() -> bool:
    if not shutil.which("docker"):
        return False
    r = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False)  # noqa: S603,S607
    return r.returncode == 0


needs_mediamtx = pytest.mark.skipif(not _docker_ok(), reason=f"docker or the {IMAGE} image is not available")


class Stack:
    def __init__(self) -> None:
        self.rtmp = _free_port()
        self.rtsp = _free_port()
        self.api = _free_port()
        self.name = f"oc-mtx-{uuid.uuid4().hex[:8]}"
        self.worker: LiveWorker | None = None
        self.task: asyncio.Task[None] | None = None
        self.pushers: list[subprocess.Popen[bytes]] = []

    def push(self, session_id: str, key: str, seconds: int = 90) -> subprocess.Popen[bytes]:
        p = subprocess.Popen(  # noqa: S603
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-re",  # noqa: S607
             "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
             "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-f", "flv", f"rtmp://127.0.0.1:{self.rtmp}/live/{session_id}?key={key}"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )  # fmt: skip
        self.pushers.append(p)
        return p


@pytest_asyncio.fixture
async def stack(live_factory, media_worker, tmp_path: Path) -> AsyncIterator[tuple[Stack, object]]:  # type: ignore[no-untyped-def]
    st = Stack()
    live_dir = Path(get_settings().live_dir)  # the in-process Celery worker reads this same folder
    shutil.rmtree(live_dir, ignore_errors=True)
    live_dir.mkdir(parents=True)
    over = {
        "LIVE_DIR": str(live_dir),
        "LIVE_RECONNECT_GRACE_SECONDS": "8",
        "DIRECT_URL_ALLOW_PRIVATE": "true",  # the link test serves a stream from this machine
        "MEDIAMTX_API_URL": f"http://127.0.0.1:{st.api}",
        "MEDIAMTX_RTSP_URL": f"rtsp://127.0.0.1:{st.rtsp}",
        "RTMP_PUBLIC_HOST": f"127.0.0.1:{st.rtmp}",
    }
    api = await live_factory(**over)
    cfg = tmp_path / "mediamtx.yml"
    cfg.write_text(
        f"""logLevel: warn
metrics: no
pprof: no
playback: no
hls: no
webrtc: no
srt: no
moq: no
api: yes
apiAddress: 127.0.0.1:{st.api}
rtmp: yes
rtmpAddress: 127.0.0.1:{st.rtmp}
rtsp: yes
rtspAddress: 127.0.0.1:{st.rtsp}
rtspTransports: [tcp]
rtpAddress: 127.0.0.1:{_free_port()}
rtcpAddress: 127.0.0.1:{_free_port()}
authMethod: http
authHTTPAddress: {api.url}/api/v1/live/auth
authHTTPExclude:
  - action: api
paths:
  all_others:
"""
    )
    subprocess.run(  # noqa: S603
        ["docker", "run", "-d", "--rm", "--name", st.name, "--network", "host",  # noqa: S607
         "-v", f"{cfg}:/mediamtx.yml:ro", IMAGE],
        check=True, capture_output=True,
    )  # fmt: skip
    for _ in range(100):
        try:
            if httpx.get(f"http://127.0.0.1:{st.api}/v3/paths/list", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        raise AssertionError("MediaMTX did not start")
    settings = make_settings(COOKIE_SECURE=False, **over)
    engine = make_engine(settings.database_url)
    redis = Redis.from_url(REDIS_URL)
    st.worker = LiveWorker(settings, make_sessionmaker(engine), redis)
    st.task = asyncio.create_task(st.worker.run())
    for _ in range(50):  # the API refuses to create a session until the worker's heartbeat exists
        if await redis.exists("live:heartbeat"):
            break
        await asyncio.sleep(0.1)
    try:
        yield st, api
    finally:
        for p in st.pushers:
            if p.poll() is None:
                p.kill()
            p.wait()
        st.worker.stopping = True
        await asyncio.wait_for(st.task, 30)
        subprocess.run(["docker", "rm", "-f", st.name], capture_output=True, check=False)  # noqa: S603,S607
        await redis.delete("live:heartbeat")
        await redis.aclose()
        await engine.dispose()
        get_settings.cache_clear()


async def _until(fn, timeout: float = 40.0, every: float = 0.5):  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while True:
        v = await fn()
        if v:
            return v
        if time.monotonic() > end:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(every)


def _probe(path: Path) -> float:
    out = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],  # noqa: S607
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return float(out.stdout.strip())


@needs_mediamtx
async def test_obs_push_records_and_cuts_while_streaming(stack, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    st, api = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=60) as c:
        h = await setup_admin(c)
        pid = await make_project(c, h)
        r = await c.post(f"{API}/projects/{pid}/live", headers=h, json={"kind": "rtmp", "title": "Friday show"})
        assert r.status_code == 201, r.text
        s = r.json()
        sid, key = s["id"], s["publish"]["stream_key"].split("key=")[1]
        assert s["status"] == "waiting" and s["publish"]["server"].endswith("/live")
        # the secret is never returned again
        again = (await c.get(f"{API}/live/{sid}", headers=h)).json()
        assert key not in str(again) and "publish" not in again

        # wrong key and an unknown session cannot publish
        bad = st.push(sid, "wrong-key", seconds=5)
        assert bad.wait(timeout=30) != 0
        assert (await c.get(f"{API}/live/{sid}", headers=h)).json()["status"] == "waiting"

        push = st.push(sid, key)

        async def has_segments() -> dict | None:
            d = (await c.get(f"{API}/live/{sid}", headers=h)).json()
            return d if d["status"] == "live" and d["buffer"]["segments"] >= 3 else None

        d = await _until(has_segments, timeout=60)
        assert d["timeline_ms"] > 12_000

        # cut the last 15 seconds WHILE the stream is still running
        assert push.poll() is None
        cut = await c.post(f"{API}/live/{sid}/cut", headers=h, json={"last_seconds": 15, "title": "Hot moment"})
        assert cut.status_code == 202, cut.text
        src = await wait_source(c, h, cut.json()["source_id"], timeout=120)
        assert src["status"] == "ready", str(src)[:2500]
        assert push.poll() is None, "the stream must still be running when the clip is ready"
        assert (await c.get(f"{API}/live/{sid}", headers=h)).json()["status"] == "live"
        assert 10 <= cut.json()["range"]["duration_ms"] / 1000 <= 20

        # end it: recording stops, status ends, the buffer is still there for cutting
        e = await c.post(f"{API}/live/{sid}/end", headers=h)
        assert e.status_code == 200

        async def ended() -> bool:
            return (await c.get(f"{API}/live/{sid}", headers=h)).json()["status"] == "ended"

        await _until(ended, timeout=30)
        after = await c.post(f"{API}/live/{sid}/cut", headers=h, json={"last_seconds": 5})
        assert after.status_code == 202, after.text
        # and nobody can publish to an ended session
        late = st.push(sid, key, seconds=5)
        assert late.wait(timeout=30) != 0


@needs_mediamtx
async def test_reconnect_inside_grace_continues_and_after_grace_ends(stack) -> None:  # type: ignore[no-untyped-def]
    st, api = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=60) as c:
        h = await setup_admin(c)
        pid = await make_project(c, h)
        s = (await c.post(f"{API}/projects/{pid}/live", headers=h, json={"kind": "rtmp"})).json()
        sid, key = s["id"], s["publish"]["stream_key"].split("key=")[1]

        async def status(want: str):  # type: ignore[no-untyped-def]
            async def f() -> bool:
                return (await c.get(f"{API}/live/{sid}", headers=h)).json()["status"] == want

            return f

        p1 = st.push(sid, key)
        await _until(await status("live"), timeout=60)
        await asyncio.sleep(8)
        p1.kill()
        await _until(await status("reconnecting"), timeout=30)
        p2 = st.push(sid, key)
        await _until(await status("live"), timeout=60)
        await asyncio.sleep(8)
        d = (await c.get(f"{API}/live/{sid}", headers=h)).json()
        assert d["buffer"]["segments"] >= 2
        # a second stretch is a new epoch folder and the timeline kept counting through the gap
        assert any(n.startswith("e001/") for n in [p.name + "/" + f.name for p in (Path(get_dir(st)) / sid).glob("e*") for f in p.glob("seg-*.ts")])  # fmt: skip
        p2.kill()
        await _until(await status("reconnecting"), timeout=30)
        await _until(await status("ended"), timeout=40)  # grace is 8 s in this test


def get_dir(st: Stack) -> str:
    assert st.worker is not None
    return st.worker.s.live_dir


@needs_mediamtx
async def test_capacity_and_auth_surface(stack) -> None:  # type: ignore[no-untyped-def]
    st, api = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=60) as c:
        h = await setup_admin(c)
        pid = await make_project(c, h)
        made = [await c.post(f"{API}/projects/{pid}/live", headers=h, json={"kind": "rtmp"}) for _ in range(3)]
        assert [m.status_code for m in made] == [201, 201, 409]
        assert made[2].json()["code"] == "live_capacity"
        # the callback refuses anything that came through a proxy
        r = await c.post(f"{API}/live/auth", json={"action": "read"}, headers={"X-Forwarded-For": "1.2.3.4"})
        assert r.status_code == 403
        # read access is for the worker only
        r = await c.post(f"{API}/live/auth", json={"action": "read", "path": "live/x", "user": "x", "password": "y"})
        assert r.status_code == 403


def _has_ytdlp() -> bool:
    import importlib.util

    return importlib.util.find_spec("yt_dlp") is not None


@needs_mediamtx
@pytest.mark.skipif(not _has_ytdlp(), reason="SKIPPED: yt-dlp is not installed here (it lives in the ingest image)")
async def test_link_session_records_a_local_hls_live_stream_through_ytdlp(
    stack, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    """A real live HLS stream served from this machine stands in for a live link. This proves the yt-dlp -> ffmpeg
    recording path works; it does NOT prove anything about YouTube."""
    import functools
    import http.server

    st, api = stack
    hls = tmp_path / "hls"
    hls.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(hls))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    ff = subprocess.Popen(  # noqa: S603
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-re",  # noqa: S607
         "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25", "-f", "lavfi", "-i", "sine=frequency=440",
         "-t", "80", "-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-f", "hls", "-hls_time", "2", "-hls_list_size", "8", "-hls_flags", "delete_segments+omit_endlist",
         str(hls / "live.m3u8")],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        async with httpx.AsyncClient(base_url=api.url, timeout=60) as c:
            h = await setup_admin(c)
            pid = await make_project(c, h)
            assert (
                await c.put(f"{API}/settings/ingest", headers=h, json={"enabled": True, "daily_limit": 5})
            ).status_code == 200
            url = f"http://127.0.0.1:{httpd.server_address[1]}/live.m3u8"
            r = await c.post(
                f"{API}/projects/{pid}/live", headers=h, json={"kind": "link", "url": url, "attested": True}
            )
            assert r.status_code == 201, r.text
            sid = r.json()["id"]

            async def segs() -> bool:
                d = (await c.get(f"{API}/live/{sid}", headers=h)).json()
                return d["status"] == "live" and d["buffer"]["segments"] >= 2

            await _until(segs, timeout=90)
            cut = await c.post(f"{API}/live/{sid}/cut", headers=h, json={"last_seconds": 10})
            assert cut.status_code == 202, cut.text
            assert (await wait_source(c, h, cut.json()["source_id"], timeout=120))["status"] == "ready"
    finally:
        ff.kill()
        ff.wait()
        httpd.shutdown()


@pytest.mark.skip(reason="SKIPPED: needs a real, running YouTube live stream and outbound access to YouTube; D-100")
def test_youtube_live_link_is_not_verified() -> None:
    raise AssertionError("never runs")
