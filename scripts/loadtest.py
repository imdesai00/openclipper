#!/usr/bin/env python3
"""A small, honest load test for a running OpenClipper (SPEC §12). Standard library only.

    OC_URL=http://127.0.0.1:8080 OC_EMAIL=... OC_PASSWORD=... python3 scripts/loadtest.py [--seconds 20] [--videos 8]

It measures what THIS machine does with THIS stack, and prints the machine it ran on. The numbers mean nothing for any other
machine, and a laptop's numbers are not a capacity plan. Two things are measured:

 A. read traffic: N concurrent signed-in users each looping over the screens people actually load (dashboard, project list,
    project, video, clip, notifications). Requests per second and latency percentiles at several concurrency levels.
 B. processing throughput: K small videos uploaded at once and processed by the real workers; the time until each is ready.

It creates a project named "loadtest" with a few videos and leaves it (delete it afterwards). Run it against a TEST stack:
the API's per-IP rate limit (API_RATE_LIMIT_PER_MINUTE, default 600) is part of what it measures, and it will report the 429s."""

from __future__ import annotations

import argparse
import base64
import json
import os
import platform
import statistics
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

URL = os.environ.get("OC_URL", "http://127.0.0.1:8080").rstrip("/")
API = f"{URL}/api/v1"
EMAIL = os.environ.get("OC_EMAIL", "ada@example.com")
PASSWORD = os.environ.get("OC_PASSWORD", "correct horse battery")


def call(method: str, path: str, token: str | None = None, body: object | None = None, raw: bytes | None = None,
         headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes, float]:
    h = dict(headers or {})
    if token:
        h["Authorization"] = f"Bearer {token}"
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(path if path.startswith("http") else API + path, data=data, method=method, headers=h)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            out = r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        out = e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    return (*out, time.perf_counter() - t0)


def js(method: str, path: str, token: str | None = None, body: object | None = None) -> tuple[int, dict]:  # type: ignore[type-arg]
    code, _, raw, _ = call(method, path, token, body)
    return code, (json.loads(raw) if raw else {})


def pct(xs: list[float], p: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, int(len(s) * p))] if s else float("nan")


def machine() -> dict[str, object]:
    mem = ""
    try:
        mem = next(ln.split()[1] for ln in Path("/proc/meminfo").read_text().splitlines() if ln.startswith("MemTotal"))
        mem = f"{int(mem) / 1048576:.1f} GiB"
    except (OSError, StopIteration):
        pass
    return {"cpus": os.cpu_count(), "memory": mem, "os": platform.platform(), "python": platform.python_version(),
            "docker": subprocess.run(["docker", "--version"], capture_output=True, text=True).stdout.strip()}  # noqa: S603, S607


def sign_in() -> str:
    code, st = js("GET", "/setup/status")
    if code == 200 and st.get("setup_required"):
        code, r = js("POST", "/setup/admin", body={"email": EMAIL, "display_name": "Load Test", "password": PASSWORD})
        assert code == 201, r
        return str(r["access_token"])
    code, r = js("POST", "/auth/login", body={"email": EMAIL, "password": PASSWORD})
    if code != 200:
        raise SystemExit(f"cannot sign in as {EMAIL}: {r}")
    return str(r["access_token"])


def upload(token: str, pid: str, path: Path) -> None:
    size = path.stat().st_size
    md = ",".join(f"{k} {base64.b64encode(v.encode()).decode()}" for k, v in {"project_id": pid, "filename": path.name, "attested": "true"}.items())
    tus = {"Tus-Resumable": "1.0.0"}
    code, hdr, _, _ = call("POST", "/uploads", token, headers={**tus, "Upload-Length": str(size), "Upload-Metadata": md})
    assert code == 201, code
    loc = hdr["location"]
    code, _, _, _ = call("PATCH", loc if loc.startswith("http") else URL + loc, token, raw=path.read_bytes(), headers={**tus, "Content-Type": "application/offset+octet-stream", "Upload-Offset": "0"})
    assert code == 204, code


def reads(token: str, paths: list[str], workers: int, seconds: float) -> dict[str, object]:
    stop = time.monotonic() + seconds
    lat: list[float] = []  # only answered requests: a 429 is the rate limiter saying no, not a measurement of the screen
    codes: Counter[int] = Counter()
    lock = threading.Lock()

    def loop(i: int) -> None:
        n = i
        while time.monotonic() < stop:
            code, _, _, dt = call("GET", paths[n % len(paths)], token)
            n += 1
            with lock:
                codes[code] += 1
                if code == 200:
                    lat.append(dt)

    t0 = time.monotonic()
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(loop, range(workers)))
    wall = time.monotonic() - t0
    ok = lat
    total = sum(codes.values())
    return {"concurrency": workers, "answered": len(ok), "answered_per_s": round(len(ok) / wall, 1), "rate_limited_429": codes.get(429, 0),
            "other_errors": total - len(ok) - codes.get(429, 0),
            "p50_ms": round(pct(ok, 0.5) * 1000) if ok else None, "p95_ms": round(pct(ok, 0.95) * 1000) if ok else None,
            "p99_ms": round(pct(ok, 0.99) * 1000) if ok else None, "max_ms": round(max(ok) * 1000) if ok else None,
            "valid": codes.get(429, 0) < 0.01 * total}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=15)
    ap.add_argument("--videos", type=int, default=8)
    ap.add_argument("--levels", default="1,4,16,32")
    args = ap.parse_args()

    result: dict[str, object] = {"machine": machine(), "url": URL}
    token = sign_in()
    code, p = js("POST", "/projects", token, {"name": "loadtest"})
    assert code == 201, p
    pid = p["id"]

    tmp = Path(tempfile.mkdtemp(prefix="oc-load-"))
    videos = []
    for i in range(args.videos):
        v = tmp / f"load-{i}.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=25:duration=6",  # noqa: S603, S607
                        "-f", "lavfi", "-i", f"sine=frequency={300 + 40 * i}:duration=6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(v)], check=True)
        videos.append(v)
    print(f"[load] machine: {result['machine']}")

    print(f"[load] B. processing: {args.videos} videos of 6 s uploaded at once ...", flush=True)
    t0 = time.monotonic()
    with ThreadPoolExecutor(args.videos) as ex:
        list(ex.map(lambda v: upload(token, pid, v), videos))
    uploaded = time.monotonic() - t0
    ready_at: dict[str, float] = {}
    while time.monotonic() - t0 < 600:
        _, items = js("GET", f"/projects/{pid}/sources?limit=100", token)
        for s in items.get("items", []):
            if s["status"] in ("ready", "failed") and s["id"] not in ready_at:
                ready_at[s["id"]] = time.monotonic() - t0
        if len(ready_at) >= args.videos:
            break
        time.sleep(0.5)
    _, items = js("GET", f"/projects/{pid}/sources?limit=100", token)
    states = Counter(s["status"] for s in items.get("items", []))
    times = sorted(ready_at.values())
    result["processing"] = {"videos": args.videos, "upload_all_s": round(uploaded, 1), "states": dict(states),
                            "first_ready_s": round(times[0], 1) if times else None, "median_ready_s": round(statistics.median(times), 1) if times else None,
                            "last_ready_s": round(times[-1], 1) if times else None, "total_s": round(times[-1], 1) if times else None,
                            "videos_per_minute": round(len(times) / (times[-1] / 60), 1) if times and times[-1] else None}
    print(f"[load]    {result['processing']}")

    sid = items["items"][0]["id"]
    code, clip = js("POST", f"/sources/{sid}/clips", token, {"start_ms": 500, "end_ms": 4000})
    paths = ["/dashboard", "/projects", f"/projects/{pid}", f"/projects/{pid}/sources", f"/sources/{sid}",
             f"/clips/{clip['id']}" if code == 201 else "/notifications", "/notifications"]
    print("[load] A. reads (a rotating mix of 7 screens' requests) ...", flush=True)
    rows = []
    for n in [int(x) for x in args.levels.split(",")]:
        r = reads(token, paths, n, args.seconds)
        rows.append(r)
        print(f"[load]    {r}")
        if not r["valid"]:
            print("[load]    ^ over 1% of requests were rate limited (HTTP 429): these latencies are NOT a read measurement. "
                  "Raise API_RATE_LIMIT_PER_MINUTE on this test stack and run again.")
    result["reads"] = rows
    out = Path("loadtest-result.json")
    out.write_text(json.dumps(result, indent=2))
    print(f"[load] written to {out.resolve()}. Delete the 'loadtest' project when you are done.")


if __name__ == "__main__":
    main()
