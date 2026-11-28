#!/usr/bin/env python3
"""The restore test (SPEC §12): prove that a backup really brings the data back.

    python3 scripts/restore_test.py --yes-destroy-this-stack         (or: make restore-test)

!!! This DESTROYS the data of the running stack (database, queue, stored media). Use a test stack, never one you care about.

What it does, using only the public API and the scripts a person would use:
  1. makes real data: an admin (or signs in), a project, a real uploaded video that is processed, and a clip
  2. runs scripts/backup.sh
  3. deletes the database, queue and media volumes and starts a fresh stack (it checks the stack really is empty)
  4. runs scripts/restore.sh
  5. checks: the same admin can sign in, the project, video and clip are back, and the video's bytes are identical
  6. checks that restore refuses without --yes, and refuses a damaged backup, and in both cases changes nothing
Needs docker compose, ffmpeg and python3 on this machine. Reads OC_URL (default http://127.0.0.1:8080), OC_EMAIL, OC_PASSWORD."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("OC_URL", "http://127.0.0.1:8080").rstrip("/")
EMAIL = os.environ.get("OC_EMAIL", "ada@example.com")
PASSWORD = os.environ.get("OC_PASSWORD", "correct horse battery")
API = f"{URL}/api/v1"


def say(msg: str) -> None:
    print(f"[restore-test] {msg}", flush=True)


def fail(msg: str) -> None:
    print(f"[restore-test] FAIL: {msg}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def check(ok: bool, what: str) -> None:
    say(("ok   " if ok else "FAIL ") + what)
    if not ok:
        raise SystemExit(1)


def call(method: str, path: str, token: str | None = None, body: object | None = None, raw: bytes | None = None,
         headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    h = dict(headers or {})
    if token:
        h["Authorization"] = f"Bearer {token}"
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(API + path if path.startswith("/") else path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def js(method: str, path: str, token: str | None = None, body: object | None = None) -> tuple[int, dict]:  # type: ignore[type-arg]
    code, _, raw = call(method, path, token, body)
    return code, (json.loads(raw) if raw else {})


def sh(*cmd: str, check_rc: bool = True) -> subprocess.CompletedProcess[str]:
    r = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)  # noqa: S603
    if check_rc and r.returncode != 0:
        fail(f"{' '.join(cmd)} -> {r.returncode}\n{r.stdout[-800:]}\n{r.stderr[-800:]}")
    return r


def wait_api(timeout: float = 180) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if call("GET", "/setup/status")[0] == 200:
                return
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(2)
    fail("the API did not come back")


def sign_in() -> str:
    code, st = js("GET", "/setup/status")
    if code == 200 and st.get("setup_required"):
        code, r = js("POST", "/setup/admin", body={"email": EMAIL, "display_name": "Restore Test", "password": PASSWORD})
        if code != 201:
            fail(f"could not create the admin: {r}")
        return str(r["access_token"])
    code, r = js("POST", "/auth/login", body={"email": EMAIL, "password": PASSWORD})
    if code != 200:
        fail(f"cannot sign in as {EMAIL} (set OC_EMAIL / OC_PASSWORD): {r}")
    return str(r["access_token"])


def upload(token: str, project_id: str, path: Path) -> str:
    size = path.stat().st_size
    md = ",".join(f"{k} {base64.b64encode(v.encode()).decode()}" for k, v in
                  {"project_id": project_id, "filename": path.name, "attested": "true"}.items())
    tus = {"Tus-Resumable": "1.0.0"}
    code, hdr, _ = call("POST", "/uploads", token, headers={**tus, "Upload-Length": str(size), "Upload-Metadata": md})
    if code != 201:
        fail(f"upload create failed: {code}")
    loc = hdr["location"]
    code, _, _ = call("PATCH", loc if loc.startswith("http") else URL + loc, token, raw=path.read_bytes(),
                      headers={**tus, "Content-Type": "application/offset+octet-stream", "Upload-Offset": "0"})
    if code != 204:
        fail(f"upload failed: {code}")
    end = time.monotonic() + 180
    while time.monotonic() < end:
        code, items = js("GET", f"/projects/{project_id}/sources", token)
        if items.get("items") and items["items"][0]["status"] in ("ready", "failed"):
            if items["items"][0]["status"] != "ready":
                fail(f"the video failed to process: {items['items'][0]}")
            return str(items["items"][0]["id"])
        time.sleep(1)
    fail("the video did not become ready")
    return ""


def proxy_sha(token: str, source_id: str) -> str:
    code, src = js("GET", f"/sources/{source_id}", token)
    url = src["proxy_url"]
    _, _, body = call("GET", url if url.startswith("http") else URL + url)
    return hashlib.sha256(body).hexdigest()


def main() -> None:
    if "--yes-destroy-this-stack" not in sys.argv:
        print(__doc__)
        raise SystemExit("Refusing to run without --yes-destroy-this-stack.")
    for tool in ("docker", "ffmpeg"):
        if not shutil.which(tool):
            fail(f"{tool} is not installed")

    say("1. making real data")
    wait_api()
    token = sign_in()
    code, p = js("POST", "/projects", token, {"name": "Restore test"})
    check(code == 201, "project created")
    pid = p["id"]
    tmp = Path(tempfile.mkdtemp(prefix="oc-restore-"))
    video = tmp / "restore-test.mp4"
    sh("ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=4",
       "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video))
    sid = upload(token, pid, video)
    check(True, "video uploaded and processed")
    before_sha = proxy_sha(token, sid)
    code, clip = js("POST", f"/sources/{sid}/clips", token, {"start_ms": 500, "end_ms": 3000, "title": "Kept clip"})
    check(code == 201, "clip created")
    _, dash = js("GET", "/dashboard", token)
    counts_before = {k: dash[k] for k in ("projects", "sources", "clips")}

    say("2. backing up")
    r = sh("bash", "scripts/backup.sh", "--force", str(tmp / "backups"))
    folder = next((tmp / "backups").glob("openclipper-*"))
    manifest = json.loads((folder / "manifest.json").read_text())
    check(manifest["includes_media"] and manifest["counts"]["clips"] >= 1, f"backup made: {manifest['counts']}")
    check((folder / "db.dump").stat().st_size > 1000 and (folder / "storage.tar").stat().st_size > 1000, "db.dump and storage.tar are not empty")
    check(not any(p.name == ".env" for p in folder.iterdir()), ".env is not in the backup")

    say("3. destroying the data")
    cfg = json.loads(sh("docker", "compose", "--profile", "*", "config", "--format", "json").stdout)
    project = cfg["name"]
    sh("docker", "compose", "--profile", "*", "down")
    for vol in ("pgdata", "redisdata", "appdata"):
        sh("docker", "volume", "rm", f"{project}_{vol}")
    sh("docker", "compose", "up", "-d", "--wait")
    wait_api()
    code, st = js("GET", "/setup/status")
    check(st.get("setup_required") is True, "the stack is empty again (setup is required)")

    say("4. refusals leave the data alone")
    r = sh("bash", "scripts/restore.sh", str(folder), check_rc=False)
    check(r.returncode == 2 and "--yes" in r.stderr, "restore without --yes refuses")
    bad = tmp / "damaged"
    shutil.copytree(folder, bad)
    with open(bad / "db.dump", "r+b") as f:
        f.seek(100)
        byte = f.read(1)
        f.seek(100)
        f.write(bytes([(byte[0] + 1) % 256]))
    r = sh("bash", "scripts/restore.sh", str(bad), "--yes", check_rc=False)
    check(r.returncode == 1 and "damaged" in r.stderr, "a damaged backup is refused")
    code, st = js("GET", "/setup/status")
    check(st.get("setup_required") is True, "...and nothing was changed")

    say("5. restoring")
    sh("bash", "scripts/restore.sh", str(folder), "--yes")
    wait_api()
    code, st = js("GET", "/setup/status")
    check(st.get("setup_required") is False, "the admin account is back (setup is no longer required)")
    code, r = js("POST", "/auth/login", body={"email": EMAIL, "password": PASSWORD})
    check(code == 200, "the same password signs in")
    token = str(r["access_token"])
    _, projects = js("GET", "/projects", token)
    check(any(x["name"] == "Restore test" for x in projects["items"]), "the project is back")
    code, src = js("GET", f"/sources/{sid}", token)
    check(code == 200 and src["status"] == "ready", "the video is back and ready")
    check(proxy_sha(token, sid) == before_sha, "the video's bytes are identical to before (sha256)")
    code, c = js("GET", f"/clips/{clip['id']}", token)
    check(code == 200 and c["title"] == "Kept clip", "the clip is back")
    _, dash = js("GET", "/dashboard", token)
    check({k: dash[k] for k in ("projects", "sources", "clips")} == counts_before, f"the totals match: {counts_before}")
    say("6. the restored system can do new work (the restored files must belong to the app, or this fails)")
    video2 = tmp / "after-restore.mp4"
    sh("ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=3",
       "-f", "lavfi", "-i", "sine=frequency=330:duration=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video2))
    code, p2 = js("POST", "/projects", token, {"name": "After restore"})
    sid2 = upload(token, p2["id"], video2)
    check(bool(sid2), "a new video uploads and is processed on the restored stack")
    shutil.rmtree(tmp, ignore_errors=True)
    say("PASSED: a backup brings the data back")


if __name__ == "__main__":
    main()
