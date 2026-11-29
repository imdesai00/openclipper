# Progress

| # | Milestone | Status | Notes |
|---|---|---|---|
| 0 | Discovery & architecture | **done** (approved) | Open: local-LLM benchmark not run (D-005); goal question Q-13 unanswered (D-015) |
| 1 | Skeleton, compose, DB, auth | **done** | all exit criteria verified, see below |
| 2 | Storage, uploads, proxy, optional ingest | **done, with one item not verifiable here** (see below) | |
| 3 | AI providers | **done, with five hosted providers unverified live** (see below) | |
| 4 | Transcription | **done** (merged; CI green on b18de45) | no diarization (D-046); accuracy measured on generated speech only |
| 5 | Scene + highlight detection, review UI | **done** (CI green on ee0e135; see below) | a 0.5B local model works but is a poor judge; no default model recommended |
| 6 | Editor, reframing, captions, render, QC | **done on §16.A steps 1-13 and 15; merged to main (PR #3); CI not run by choice (D-071)** (D-059) | no auto face tracking, intro/outro, logo, music, translation (D-058); step 14 waits for M10, step 16 for M9; fonts licence open (D-068) |
| 7 | YouTube + Instagram publishing | **skipped by the human's choice** (D-072) | nothing is published anywhere; M8 was built without it |
| 8 | Automation engine, guardrails, notifications | **done, verified locally; CI not run by choice** (D-071) | no fully-automatic mode, no email, no live trigger; spend cap is checked between steps (D-078) |
| 9 | MCP server, API tokens, confirmation, audit | **done as far as an MCP client can show; Claude Desktop itself not run; no OAuth** (D-082, D-089); verified locally, CI not run by choice | no Claude custom connector, no path import, no publish tools |
| 10 | Retention, backup/restore, hardening, load test, docs | **done on the criteria below; §16.B (17-20) cannot pass here and is reported as SKIPPED / not built** (D-095); verified locally, CI not run by choice | transcripts/metadata retention not built; no independent security review; load numbers are for one 4-core machine |
| 11 | Live | **done for OBS pushes (real MediaMTX, ffmpeg as the OBS stand-in); the YouTube live-link path is NOT verified against YouTube**; verified locally, CI not run by choice | no automatic highlights during a stream, no saved full recording, no RTMPS; CPU/RAM not budgeted |

## Milestone 1 verification (2026-11-27)
Exit criteria (SPEC §15): "`docker compose up` is healthy on a clean machine; auth tests pass".

| Check | Result | How |
|---|---|---|
| Backend unit tests | **PASS** 11/11 | `pytest tests/unit` |
| Backend integration tests (real Postgres 16, Valkey 8, Celery worker; no mocks) | **PASS** 27/27 | `pytest tests/integration` |
| Backend `ruff`, `ruff format`, `mypy --strict` | **PASS** | |
| Frontend unit tests (Vitest) | **PASS** 16/16 | `ng test` |
| Frontend lint / production build | **PASS** | |
| `docker compose up -d --build --wait` from a clean volume set | **PASS**, 6 services healthy | in this cloud sandbox, using the sandbox build override (D-013) |
| Browser E2E (Playwright, real stack, real Chromium) | **PASS** 8/8 on a fresh stack | setup wizard, validation, login, session restore on reload, invite flow, role guard, deactivation, axe WCAG 2 A/AA in light + dark, zero CSP violations |
| Data persists across `compose down` / `up` | **PASS** | admin could log in after restart |
| Migrations downgrade to base and upgrade again | **PASS** | integration test |
| Every foreign key has an index | **PASS** | integration test queries the catalog |
| GitHub Actions CI on a clean runner (backend, frontend, compose + browser E2E) | **PASS**, all 3 jobs, commit 621e5ec | `docker compose up --wait` with no sandbox override, then the same 8 Playwright tests |
| Not done: load test, independent security review, key rotation (arrives with M3), IPv6 | n/a | |

### Bugs found by testing in this milestone (all fixed)
- nginx dropped CSP/X-Frame-Options on every page (location-level `add_header`), found by checking real response headers.
- A strict CSP would have blocked Angular's inline critical-CSS loader and left the app unstyled; found by reading the built HTML, then guarded by a Playwright test that checks computed styles and CSP violations.
- Invalid nginx regex (unquoted `{8}`) crashed the frontend container; caught by the compose health check.
- Two of my own tests passed for the wrong reason (cookie never sent); rewritten to assert the exact error code.
- An un-hashed file was served with a 1-year `immutable` cache header.

## Known issues / limitations
- E2E must run against a fresh database and (within 5 minutes) a fresh login rate-limit window; repeated runs on the same stack hit the rate limiter. Documented in CONTRIBUTING.
- A refresh-token race between two browser tabs can sign one tab out (no grace window, D-019).
- `/ws/jobs` is proxied by nginx but not implemented yet (arrives with M2).
- Sandbox-only: building images needs `docker-compose.sandbox.yml` (TLS-inspecting proxy). Not needed elsewhere.
- Valkey instead of Redis (D-016) awaits your review.

## Skipped tests
None skipped. No external-credential tests exist yet.


---

## Milestone 2 verification (2026-11-27)
Exit criteria (SPEC §15, as amended by D-010): *"A 1 GB upload produces a proxy that plays in the browser"*; the YouTube-link case
applies only when the optional `ingest` profile is on.

| Check | Result | How |
|---|---|---|
| Backend unit tests | **PASS** 143/143 | `pytest tests/unit` (storage, SSRF guard, ffprobe, ranges, URL/yt-dlp parsing, waveform) |
| Backend integration tests (real Postgres, Valkey, Celery worker, ffmpeg, uvicorn, SeaweedFS; no mocks) | **PASS** 83, 1 skipped (of 84) | `pytest tests/integration` |
| Storage contract, local backend | **PASS** | same suite |
| Storage contract, S3 backend vs real SeaweedFS 4.55 (incl. 70 MB multipart) | **PASS** locally and wired into CI | `TEST_S3_ENDPOINT=...`; reported **SKIPPED** when no S3 server is configured |
| Backend `ruff`, `ruff format`, `mypy --strict` | **PASS** | |
| Frontend unit tests (Vitest) | **PASS** 41 | `ng test` |
| Frontend lint, production build | **PASS** | main bundle 79 kB gzipped |
| Compose stack healthy from clean volumes (7 services + migrate) | **PASS** | here (sandbox build override) |
| Browser E2E (Playwright, real Chromium, real stack) | **PASS** 17/17 | includes axe WCAG A/AA scans, CSP-violation watch, WebSocket, delete confirmations |
| **1.1 GB upload through the UI, network cut mid-upload, automatic resume, 720p proxy plays in Chromium** | **PASS** | `E2E_LARGE=1`, 13 s end to end on this machine |
| Optional `ingest` profile builds, starts, reports a live heartbeat, self-updates yt-dlp into its volume | **PASS** | image has yt-dlp 2026.11.23 and Deno 2.1.4, runs as uid 10001 |
| **Real YouTube download** | **SKIPPED, NOT VERIFIED** | Sandbox: TLS interception (`CERTIFICATE_VERIFY_FAILED`). GitHub runner: reached YouTube, got its **bot check** for both test videos (a datacenter IP, as the spec predicted). In both places the failure is reported with an accurate, actionable message. Nobody has yet seen OpenClipper download a YouTube video successfully. Try it from a home connection and tell me. |
| GitHub Actions CI on a clean runner | **PASS**, all 3 jobs, commit d5fa5c4: backend, frontend, and compose + 17/17 browser tests including the 1.1 GB interrupted upload; the ingest image builds, goes healthy and reports a heartbeat | see Actions run 45951981047 |

### Bugs found by testing in this milestone (all fixed)
- **Every service was built as the optional ingest image** (it was the Dockerfile's last stage), so the API claimed a download service was running. Found by the browser test on the settings page. Compose now pins `target: runtime`.
- **Uploads failed permanently when the browser went offline**, although the UI promised they resume: tus-js-client refuses to retry while `navigator.onLine` is false. Now network errors are retried, the UI shows "Connection lost. Waiting to resume…" at once, and the upload continues by itself when the connection returns (verified with a real 1.1 GB upload).
- Waveform returned 2013 buckets for a 2000 target (decoded audio is slightly longer than the container says). Buckets are now merged to the target.
- yt-dlp errors were reported as "The download failed: null", and TLS failures were not recognised. Fixed and tested.
- yt-dlp's self-updater could not write uv's cache directory, so it never updated. Fixed (`UV_CACHE_DIR`).
- The S3 test fixture leaked one bucket per test; SeaweedFS ran out of volumes mid-run. One bucket per module now, deleted at the end.
- The delete dialogs were rendered (hidden) for viewers who cannot delete anything. Now only rendered when the action is allowed.
- Test-only mistakes caught on the way: a cookie that never reached the server made two tests pass for the wrong reason; wrong expectations for WebSocket handshake rejection, ffmpeg sine amplitude and metadata whitespace.

### What this means for the YouTube feature
The plumbing is real and tested (admin switch, daily limit, worker liveness, queue routing, error mapping, self-updating yt-dlp, DRM/channel/live refusal, isolated container). The **download itself is unproven** because both places I could test from are blocked. Treat link downloads as experimental until you have run one successfully on your own network.

### Not built in this milestone (documented, not hidden)
- PO-token sidecar and a user-supplied cookies file for yt-dlp (D-026).
- Per-process memory/CPU limits for ffmpeg beyond container limits (D-022).
- Audio-only sources (D-021, **your decision needed**, Q-14).
- Project member management has an API and tests but no screen yet.
- `S3` compose profile (the adapter exists and passes its contract tests; the SeaweedFS service is not in `docker-compose.yml` yet, and the app has not been run end to end with `STORAGE_BACKEND=s3`).
- Retention/cleanup of expired media (Milestone 10); `asset_leases` are written so it can respect them.

### Known issues / limitations
- A refresh-token race between two tabs can sign one tab out (D-019). Unchanged.
- Admin dashboards show counts only; no charts.
- The sandbox build override is still needed here for the TLS proxy and Docker Hub rate limits (D-013, D-028).

## Skipped tests (reported, never counted as passed)
| Test | Reason |
|---|---|
| Storage contract, S3 variant, when `TEST_S3_ENDPOINT` is unset | no S3-compatible server configured (runs in CI and in the local run above) |
| `test_large_object_uses_multipart...[local]` | multipart is specific to S3 |
| Real YouTube download | blocked by TLS interception in this sandbox |

---

## Milestone 3 verification (2026-11-27)
Exit criteria (SPEC §15): *"Local-only and remote-only test prompts both succeed; key never visible in any API response."*

| Check | Result | How |
|---|---|---|
| **Local-only prompt through the real route, real Ollama + real model** | **PASS** | `qwen2.5:0.5b` answers "pong"; tokens counted, cost 0, usage logged; also through the browser UI |
| **Remote-only prompt** | **PASS against a real HTTP server speaking the OpenAI protocol; NOT verified against any hosted service** | no API keys exist in this environment. Mode REMOTE/HYBRID/LOCAL enforcement, key transmission, retries, cost and failure handling are tested end to end against that server. The five hosted adapters are tested against fixtures only. |
| **Key never visible in any API response** | **PASS** | one test exercises every AI endpoint, the usage report, error responses, application logs, audit log and every AI table in the database, with a server that echoes the key back in its error text |
| Backend unit tests | **PASS** 180/180 (36 new: vault, adapters) | |
| Backend integration tests (real Postgres, Valkey, Celery, ffmpeg, uvicorn, SeaweedFS, Ollama) | **PASS** 115, **6 SKIPPED** (of 121) | |
| Frontend unit tests | **PASS** 52 (11 new) | |
| Browser E2E (real Chromium + real stack incl. Ollama) | **PASS** 23, 1 skipped (the 1 GB test needs `E2E_LARGE=1`) | adds: add Ollama, download a model with a progress bar, route a job, run a prompt, key never shown/stored/sent back, remove provider, axe WCAG scans |
| `ruff`, `ruff format`, `mypy --strict` | **PASS** | |
| Key rotation without decrypting; wrong key changes nothing | **PASS** | integration tests drive the real CLI |
| GitHub Actions CI on a clean runner (commit 594fc49, run 45980781914) | **PASS**, all 3 jobs | backend: 180 unit + 115 integration passed, 6 skipped as listed, real Ollama model used; browser: 24/24 passed including the AI flow and the 1 GB upload |

### Bugs found by testing in this milestone (all fixed)
- "Model rejects JSON-schema mode" was remembered per service instance, but a new instance is built per request, so it would never be remembered. Now process-wide.
- A dark-mode contrast failure in the browser test turned out to be a mid-animation sample (test timing), not a defect; the scan now waits for the 150 ms transition.
- Test mistakes caught on the way: a scripted reply that was not valid JSON made a repair test fail (correctly); ambiguous locators; a fixture that reset the database under a running app.

### Skipped tests (reported, never counted as passed)
| Test | Reason |
|---|---|
| `test_real_hosted_provider[openrouter, openai, anthropic, gemini, groq]` | no API keys. Set `TEST_<KIND>_API_KEY` and `TEST_<KIND>_MODEL` to run them |
| `test_large_object_uses_multipart...[local]` | S3-only behaviour |
| 1 GB browser upload | needs `E2E_LARGE=1` (runs in CI) |

### Not built / known gaps
- **Hosted providers are unproven live** (D-032). If you have a free OpenRouter or Gemini key, running the external tests is the single most useful check you can do.
- No **default local model** is recommended: the benchmark from D-005 is still not run. The 0.5B test model is far too small for highlight detection.
- Master key from a Docker secret file (`*_FILE`) is not supported yet (D-034).
- Spend caps (daily/monthly hard stop) belong to the automation milestone; the usage data they need is recorded now.
- GPU overlay for Ollama (`docker-compose.gpu.yml`) is not written yet.
- The price editor on the models table uses a browser prompt box (works, not pretty).
- Gemini structured output is prompt-based; native schema mode was not verified against the live API.
- No charts in the usage report, tables only.

---

## Milestone 4 verification (2026-11-27)
Exit criteria (SPEC §15): *"Real transcription in the integration test; re-run reuses the cache."*

| Check | Result | How |
|---|---|---|
| **Real transcription in the integration test** | **PASS** | espeak-ng speaks three known sentences (20.5 s, 3 s gaps); the real `tiny` Whisper model transcribes them in a real Celery worker on the `asr` queue; no mocks |
| Accuracy | **PASS** (threshold 0.30) | measured word error rate **0.139** on 36 words (`tiny`, generated speech) |
| Word timings against the true positions | **PASS** | first word of each phrase starts within +0.00 / +0.32 / +0.11 s of the truth; last word ends 0.21 / 0.45 / 0.55 s early; no word lands in the silent gaps |
| **Re-run reuses the cache** | **PASS** | second request: HTTP 200 `reused`, still exactly 1 job and 1 transcript row. The same file uploaded again is served by copying the result **with no ASR service running**. `force` creates version 2 and a second job |
| Edits keep timings, never run ASR, handle conflicts | **PASS** | untouched words keep exact timings; edit creates a version with 1 job in total; a stale base version gets 409 and changes nothing; restore makes a new version; TXT/SRT/VTT exports follow |
| Language | **PASS for the plumbing**, auto-detection **not trusted** | English detected at p = 0.93. `tiny` detected generated Spanish as Italian (p = 0.57), so the test checks that a requested language is honoured and recorded |
| Failure paths visible | **PASS** | silence/tone → job fails with `no_speech`, the video stays `ready`, no empty transcript stored; no sound → 400; service down → 503; unknown language/model → 400; wrong model for language → 400; other user → 403/404 |
| Audio-only files | **PASS** | probe accepts them, `.m4a` proxy, audio player in the browser, whole flow in the browser test |
| Admin: defaults, model download with progress | **PASS** | viewer/editor get 403; the worker's heartbeat reflects downloaded models |
| Real containers (not just tests) | **PASS** | built `openclipper-asr`, started the full stack, downloaded `tiny` through the admin API, transcribed, repeated for the cache hit |
| Backend unit tests | **PASS** 198 collected (18 new: cache key, edit alignment, cues, SRT/VTT, languages) | |
| Backend integration tests | **PASS** 303 passed together with the unit tests, **24 SKIPPED** (listed below) | 8 new real-ASR tests |
| Frontend unit tests | **PASS** 66 (14 new: transcript panel, settings card) | |
| Browser E2E on a clean stack | **PASS** 19, 1 skipped (1 GB test), Ollama spec **not run here** (no Ollama in this stack; runs in CI) | adds: model download with progress, audio upload, transcribe, click-to-seek, edit, history/restore, SRT download, axe scans |
| `ruff`, `ruff format`, `mypy --strict` | **PASS** | |
| GitHub Actions CI on a clean runner (commit b18de45, run 45992021906) | **PASS**, all 3 jobs | after one failure (run 45991043844, a test-isolation deadlock in the shared test worker, fixed in b18de45). PR #1 merged into `main` as b24bb38 |

### ASR speed, measured (`scripts/bench_asr.py`, CPU, int8, 4 threads)
Machine: Intel Xeon @ 2.10 GHz, 4 cores, 16 GB RAM (this sandbox). Audio: 86.7 s of **generated** speech (8 sentences ×2, no pauses).
Median of 3 runs after the model is loaded. Real-time factor = processing time / audio length (smaller is faster).

| Model | Transcribe time | Real-time factor | WER (generated speech) | Model size |
|---|---|---|---|---|
| tiny | 5.3 s | 0.061 | 0.094 | 75 MB |
| base | 8.8 s | 0.101 | 0.025 | 145 MB |
| small (the default) | 18.3 s | 0.211 | 0.000 | 465 MB |

What this does **not** tell you: accuracy on real voices, background noise or accents (generated speech is easy and clean, so
WER here is optimistic); `medium` / `large-v3*` speed; any GPU number. The "cold load" column of the script is not a true cold
start (files were already in the OS cache). A one-hour video at RTF 0.211 would take roughly 13 minutes on this machine
(arithmetic from the measurement, not measured).

### Bugs found by testing in this milestone (all fixed)
- PyAV 19 broke faster-whisper (`metadata_errors`): pinned `av<17`, and our code decodes WAV itself.
- Audio-only files were still rejected by the upload and link allow-lists after the probe accepted them (caught by the first real-ASR test).
- The container could not download models: the `app` user has no writable home, so the Hugging Face downloader failed with a bare `OSError` (found only by running the real image; now `HF_HOME` is on the models volume and failures are logged with the cause).
- After a download finished, Settings kept showing "Download": the list comes from a heartbeat refreshed every 15 s. The task now refreshes it.
- Two "Save" buttons on Settings made an older browser test ambiguous; the new one is "Save speech defaults".
- `tidy` could leave a zero-length word when the next word's start was out of order (found by a unit test).
- Two in-process Celery test workers cannot both shut down; the test worker now serves the `asr` queue itself.

### Skipped tests (reported, never counted as passed)
Same 24 as before: no Ollama server (5, runs in CI), no hosted-provider keys (5), no S3 server (13, run in CI), 1 S3-only test.
The real-ASR tests are **SKIPPED automatically** (not passed) if faster-whisper, espeak-ng or the model download is unavailable;
here they ran. Browser: the 1 GB upload needs `E2E_LARGE=1`; the Ollama spec was excluded locally.

### Not built / known gaps
- **No speaker diarization** (D-046). Tables exist, nothing fills them.
- **Timings are not frame-accurate** (D-047) and were only measured on generated speech.
- **Accuracy on real speech is unmeasured.** No default-model recommendation is backed by a human-speech benchmark.
- **No GPU path tested.** `WHISPER_DEVICE=cuda` is supported by the adapter but there is no GPU in this environment and no compose overlay yet.
- Cancelling a transcription mid-recognition is wired (the engine checks the cancel flag between segments) but has **no dedicated test**.
- The transcript panel loads 200 segments at a time with a "Show more" button; very long transcripts were not load-tested.
- No word-level editor: you edit a whole segment's text; word timings are re-fitted as described in D-043.
- Words in the UI are not individually highlighted during playback (segment level only).
- The `av` wheel's bundled FFmpeg licence question (D-045) needs a human.

---

## Milestone 5 verification (2026-11-27)
Exit criteria (SPEC §15): *"All candidates map to real transcript words; works with a local model."*

| Check | Result | How |
|---|---|---|
| **Every candidate maps to real transcript words** | **PASS** | each candidate stores a pair of real words (segment idx, word idx); its text is read back from the stored transcript and is never stored from the model. Tests re-derive the words independently of the service and compare |
| **A model cannot invent a timestamp or a quote** | **PASS** | scripted model answers naming segments it was never shown, reversed ranges and absurd scores: the first two are refused and counted, scores are clamped. The prompt contains segment ids and says never to write times |
| **Works with a local model** | **PASS, with caveats below** | real Ollama + `qwen2.5:0.5b` through the real worker, 12 consecutive runs plus the browser test: every job ended `succeeded`, every kept clip is a real stretch of the transcript |
| Snapping, durations, padding | **PASS** | unit tests on a synthetic transcript with known sentence boundaries (28 tests) |
| Scene cuts from the real picture | **PASS** | black→white at 16 s and white→gray at 32 s are found within 200 ms |
| Reuse, force, partial failure, total failure, garbage output | **PASS** | an identical request is answered from the stored run (no model call); one unanswerable part is reported and the rest kept; all parts failing fails the job with a reason and stores nothing; invalid JSON costs at most two repairs |
| Audio-only sources | **PASS** | no scene cuts; the scene component is left out of the score instead of counting as zero |
| Authz and gating | **PASS** | no transcript 409, no model 409, no worker 503, other user 403/404, viewer cannot start or review, settings admin-only |
| Review (accept / reject / undo) | **PASS** | sticks across a reload, audited |
| Backend tests | **PASS** 347 passed, **19 SKIPPED** (366) = 227 unit + 139 integration; 29 unit and 10 integration tests are new | with a real Ollama present. Without one the 6 local-model tests are SKIPPED |
| Frontend unit tests | **PASS** 77 (11 new) | |
| Browser E2E, clean full stack incl. `worker-llm` and the included Ollama | **PASS** 29, 1 skipped (the 1 GB upload) | highlight flow: find, progress, clips whose text appears verbatim in the transcript on the same page, preview, accept survives reload, repeat request answered from the saved run |
| `ruff`, `ruff format`, `mypy --strict` | **PASS** | |
| GitHub Actions CI on a clean runner (commit ee0e135, run 46020322387) | **PASS**, all 3 jobs | backend lint, types, unit and integration (incl. the real-Ollama highlight test); frontend lint, tests, build; compose stack with `worker-llm` plus the browser suite incl. the highlight flow and the ingest check |

### What the real local model actually did (qwen2.5:0.5b, CPU, 12 runs, ~2 minute transcript, one model call per run)
- **Every run succeeded**, 4 to 23 s each (1076 prompt tokens in).
- It returned 54 candidates in total. **33 of them (61%) named segment ids that do not exist and were refused.** In 6 of the 12 runs most of its answer was invented ids. This is exactly the failure the id-only design exists for; without it those would have been fake timestamps.
- 21 clips were kept (1 to 3 per run). **Its own scores are close to useless:** it gave 100 to almost everything, so the final ranking is driven mostly by the other components. A 0.5B model is a test fixture, not a recommendation.
- **Not measured:** any larger or hosted model, quality against human-picked highlights, or any claim that the suggestions are good. **No default model is recommended yet (D-005 is still open).**

### Bugs found by testing in this milestone (all fixed)
- **Ollama silently truncates long prompts.** The adapter never set `num_ctx`, so the server's own small default applied and the START of a long transcript window would be dropped without an error. Now the context size is sent (unit test).
- A `400` from a model is deliberately treated as "this model rejects JSON-schema mode" and retried without it; my first partial-failure test assumed it was a hard failure. Tests use `403` for a real failure.
- ffmpeg's scene score is mostly **luma**: a cut between two colours of equal brightness (red to green) scores under 0.01 and is missed (found with a first fixture; now documented, D-052).
- My own test data was inconsistent (a transcript longer than the declared media) and one expected timestamp was wrong; a placeholder test that only skipped was replaced by a real one.
- A browser test guard counted projects before the list loaded and so silently **skipped** itself; it now fails loudly if its prerequisite is missing.

### Known issues / not built
- **One unexplained crash.** During development a real-model job once ended `internal_error` ("Unexpected error") after 7 s. It did not recur in 17 later runs and its traceback was not captured. The test now fails on `internal_error` and the runner logs the traceback, so a recurrence will carry evidence. Treat the stage as slightly unproven until CI has run it many times.
- **No admin UI for the highlight settings** (weights, snapping distances, window size). The API exists (`GET/PUT /api/v1/highlights/settings`); the controls are hidden because they are not built.
- **The weights are rules of thumb**, not fitted to any outcome. The UI says so under every score.
- **Scene alignment is luma-based** and misses pure colour changes; talking-head video has few cuts, so that component is often left out.
- **No clip is created yet.** Accepting a highlight only marks it; cutting, reframing, captions and export are Milestone 6.
- Windows are cut at segment boundaries, so a single transcript segment longer than the window budget gets a window of its own and may be too big for a very small model.
- Custom natural-language requests are passed to the model as written; there is no check that the model understood "five clips of 30–60 s" beyond the length limits we enforce ourselves.
- Hosted models were not used for highlights (no keys here).

### Skipped tests (reported, never counted as passed)
Without a local Ollama: the 5 M3 local-model tests and the real-model highlight test. Without keys: 5 hosted-provider tests. Without an S3 server: 13 storage tests plus 1 S3-only test. Browser: the 1 GB upload needs `E2E_LARGE=1`.


## Milestone 6 verification (2026-11-27)
Exit criterion (SPEC §15): *"MVP acceptance (§16.A) passes."* Read as steps 1-13 and 15 by the human (D-059). **Steps 14
(retention dry run and cleanup) and 16 (the same workflow over MCP) are not verified; they belong to M10 and M9.**

| Check | Result | How |
|---|---|---|
| Upload, transcribe, clip, edit, save versions (steps 1-9 in a browser) | **PASS** | `e2e/tests/y-clips.spec.ts`, real stack, real speech, real tiny speech model |
| Real final render in the container image | **PASS** | browser test downloads the MP4 and probes it with ffprobe: h264, 1080x1920, yuv420p, aac, 12 s +-0.3 s |
| Captions are burned into the picture | **PASS** | more than 500 caption-coloured pixels in a rendered frame of a dark picture |
| Loudness | **PASS within tolerance, not on target** | -15.5 LUFS measured on that clip (target -14, allowed +-2); see D-067 |
| Quality checks | **PASS** | report shown in the UI, status `pass`; unit tests cover each rule, integration tests make a black clip fail and a muted clip report silence |
| Libass size factor inside the image | **PASS** | Debian bookworm, ffmpeg 5.1.9, libass 0.17.1: all four fonts within 0.15% of the table (D-063) |
| Platform limits | **PASS (as coded)**, **limits unverified** | a 101-character YouTube title is refused in the browser and by the API; D-064 |
| Hand-edited text survives reload and is never overwritten silently | **PASS** | browser test and 409 `edited_metadata` integration test |
| Restart persistence (step 15) | **PASS** | whole stack restarted: clip at version 3, the QC-passed render and the 594,629-byte MP4 download (re-probed) all survived |
| Accessibility | **PASS** | axe (WCAG 2.0/2.1 A and AA) on the editor, the editor with a finished render, and the text tab. It first **failed**: dimmed words used `opacity-50` at 3.4:1 contrast. Fixed, rerun green. |
| CSP | **PASS** | no violations or uncaught errors in the clip session |
| Backend suite | **459 passed, 26 skipped** | ruff, ruff format, `mypy --strict app` clean. The first full run found one stale dashboard test (fixed). |
| Frontend suite | **115 passed** | lint clean, production build OK |
| Browser suite, whole | **34 passed, 2 skipped** | on a fresh stack |

### Skipped in this milestone (reported, never counted as passed)
- Browser: the 1 GB upload (needs `E2E_LARGE=1`); the highlights "same request again" test (the 0.5B model returned no clips to reuse).
- Backend: Ollama-dependent tests (including the real-model metadata test, which passed in an earlier run at 15 s for all three platforms, but was **not** run in the final full run), hosted-provider tests (no keys), S3 contract tests (no S3 server).

### Known issues and gaps (M6)
- **Not built (D-058):** automatic face or speaker tracking, intro/outro, logo, music bed, translation. Zoom is constant for the clip; only the pan moves.
- **Caption preview in the browser is an approximation** of the render (line breaking, karaoke fill). The server-compiled preview is exact. Not compared pixel for pixel: the boxed template's background colour in libass.
- **Fonts licence (D-068) needs a human decision**; Liberation 1.07.4 in Debian is GPL-2 with a font exception.
- **Platform limits (D-064) come from secondary sources and conflict**; hashtag counts are warnings for that reason.
- Loudness landed 1.5 LU under target on speech from a speech synthesiser; not investigated further (D-067).
- No scheduling, no publishing: nothing leaves the machine.
- The e2e login limit is raised on the test stack only (D-069).
- **CI has not run on this milestone, by the owner's choice (D-071).** The evidence above is local only.

### Still open from earlier milestones
PyAV/GPL licence check (D-045); repository visibility not checked; no admin UI for highlight settings; no default local model recommended (D-005); one unexplained highlight `internal_error`.

## Milestone 8 verification (2026-11-27)
Exit criterion (SPEC §15): *"Semi-auto rule runs end to end; spend cap halts the run."* Built without M7 (D-072). All verification
below is local; CI is manual-only by the owner's choice (D-071), so no GitHub run backs it.

| Check | Result | How |
|---|---|---|
| **Semi-auto rule runs end to end** | **PASS** | integration test: rule created, video uploaded afterwards, the rule started itself, ran highlights -> clips -> metadata -> final render with real ffmpeg, real Celery workers and Postgres, a scripted model; 2 clips each with a finished render whose quality status is not `fail`, metadata for all three platforms, one "ready for approval" notification, then approval recorded |
| **Spend cap halts the run** | **PASS** | a priced hosted model (scripted) cost $3.00 on the highlights call; with a $1.00 daily cap the run stopped *before* the metadata call (exactly one request reached the model), said why, notified, and the settings page shows the real spend |
| Unknown price under a cap | **PASS** | an unpriced hosted model stops the run before any call (zero requests reached it); with the cap removed the same run continues |
| Daily clip limit | **PASS** | limit 1 with 2 wanted: 1 clip made and a note says so; the next video's run halts "daily limit reached" |
| Duplicate prevention | **PASS** | second tick starts nothing; a second manual run of the same video is refused (409) |
| Emergency pause | **PASS** | pausing halts the run in progress and cancels its jobs, blocks new runs and retries, resume allows retry; the banner shows the reason to every signed-in person (browser test) |
| Failure handling | **PASS** | a model that returns garbage fails the run with the reason, notifies, and Retry completes it |
| Owner deactivated | **PASS** | the run halts with "no longer has an active account" |
| Access | **PASS** | viewers cannot create rules; non-members get 404; pause, caps and webhook are admin-only; notifications are private |
| Webhook | **PASS, delivery to a real service not verified** | URL stored encrypted and shown only as a mask; internal addresses refused; delivery through a mock transport records `sent` or `failed` with a reason that never contains the URL; in the browser a test message reached the bell and the unreachable webhook was reported as failed |
| Real recognition through a real rule (browser) | **PASS** | a manual run and a self-started run both ended `Finished` with the words in the transcript |
| Accessibility, CSP | **PASS** | axe on the rule form, runs list, settings card and notification panel; no CSP errors |
| Backend suite | **492 passed, 26 skipped** | ruff, ruff format, `mypy --strict app` clean; migration 0007 up/down/up and `alembic check` clean |
| Frontend suite | **139 passed** | lint clean, production build OK |
| Browser suite, whole, on a fresh stack | **42 passed, 1 skipped** | the skip is the 1 GB upload (needs `E2E_LARGE=1`) |

### Skipped (reported, never counted as passed)
Ollama-dependent tests, hosted-provider tests (no keys), S3 contract tests (no server), the 1 GB browser upload.

### Found by the tests while building
Two real bugs (a read of an expired object after a rollback crashed the failure path; a halted run reported the wrong step), one design
flaw (a run with no clips was asking for approval; it now ends `completed`), an unindexed foreign key (project rule), and the spec's
own skip check being wrong (`ffmpeg --version`) which silently skipped the first test until fixed.

### Known issues and gaps (M8)
- **No publishing, no fully-automatic mode, no email, no "live session ended" trigger** (D-072 to D-075).
- **The spend cap is checked between steps** and can be overshot by one step (D-078). It counts all AI spend.
- **Triggers are polled** about every 20 s (D-077).
- **Webhook:** one attempt, no retry; DNS-rebinding window between the check and the send (D-080); never delivered to a real service here.
- **Highlights, clips, metadata and render are not run through a rule in the container image** (D-081): they are covered by integration tests with a scripted model on the developer machine.
- **"Approve" does nothing yet** except record the decision (D-079).
- **Highlight length settings are global** (default 20 to 90 s) and a source shorter than that cannot be clipped by a rule; the run fails with the reason.
- A rule's step list cannot skip *transcribe* when a source has no transcript and the step is off: it fails with "There are no highlights" or similar.
- The ready-for-approval notification goes only to the rule's owner; failures go to the owner and every admin.
- Not run on CI by choice (D-071). Nothing from M8 is pushed.

## Milestone 9 verification (2026-11-28)
Exit criterion (SPEC §15): *"Claude Desktop runs the MVP workflow through tools."* **Claude Desktop could not be run here.** What was
done instead is driving every tool with the MCP SDK's own client (D-089). A person should run it once with Claude Desktop and report.

| Check | Result | How |
|---|---|---|
| **The whole workflow through tools only** | **PASS (with the SDK client, not Claude Desktop)** | integration test over stdio: create project, check the video, transcript (kept, not redone), find highlights (scripted model), read them, make a clip, edit it (new version), choose captions and read the SRT, write metadata for 3 platforms, render, poll the job, download the MP4 from the link and **probe it with ffprobe** (h264, 1080x1080), storage and usage reports |
| Two-step delete | **PASS** | step one deleted nothing; wrong code refused; correct code deleted; the API (not just the tool) refuses a token that skips step one; code is bound to one project and one person, single use, five minutes (each tested) |
| Tokens and scopes | **PASS** | 24 integration tests: shown once, stored as a hash, read/write/delete each enforced and independent, the allow-list (12 sensitive endpoints refused for an admin's full-scope token), viewer's token cannot write, expired / revoked / deactivated-owner refused at once, rate limit per token, invalid input |
| Audit | **PASS** | every call (allowed and refused) is an `audit_logs` row with the tool name; neither the token nor any part of it appears anywhere in the log |
| Stdio and HTTP transports | **PASS** | HTTP: two callers with different tokens on one server see only their own data; no Authorization header is refused; an unknown `Host` header is refused (HTTP 421) |
| Real container | **PASS** | `scripts/mcp_smoke.py` against the built `mcp` container: 21 tools, create, two-step delete, unknown Host refused, token revoked |
| Browser (tokens page) | **PASS** | make, shown once with a ready configuration, usable against the real API, cannot write/reach accounts/make tokens, two-step delete, revoke stops it at once; axe clean; no CSP errors |
| MCP package tests | **17 passed** | the exact REST call each tool makes, input validation before any request, the token never in an error |
| Backend suite | **520 passed, 26 skipped** | ruff, ruff format, `mypy --strict app` clean (the MCP package is `mypy --strict` clean too); migration 0008 up/down/up and `alembic check` clean |
| Frontend suite | **145 passed** | lint clean, production build OK |
| Browser suite, whole, fresh stack | **47 passed, 2 skipped** | skips: the 1 GB upload (needs `E2E_LARGE=1`) and the highlights-reuse test (the 0.5B model returned no clips to reuse) |

### Skipped (reported, never counted as passed)
Ollama-dependent tests, hosted-provider tests (no keys), S3 contract tests (no server), the two browser tests above.

### Found by the tests while building (all fixed)
- **A Milestone 6 bug:** deleting a project that held a rendered clip failed with HTTP 500 (D-090). No earlier test deleted a whole
  project with a render. Regression test added and shown to fail without the fix.
- Refused calls by a valid token were not audited (only successes were): fixed.
- The MCP server closed a REST client it had been handed (broke reuse): it now closes only what it made.
- My transcription tool claimed an existing transcript was kept but the API still needed the speech worker: the tool now checks first.

### Known issues and gaps (M9)
- **Claude Desktop itself not run** (D-089). **No OAuth**, so no Claude custom connector, and SPEC §16.B step 20 is not verified (D-082).
- **No `publish_clip` / `schedule_clip`** (D-084); no `publish` scope. The two-step mechanism is ready for them.
- **No path import and no file upload through a tool** (D-083): Claude sends the person to the project page.
- The tool name in the audit log is claimed by the caller (D-086); the token id and route are the facts. No screen shows the audit log.
- A token's rate limit is a fixed one-minute window.
- The remote-exposure examples (Caddy, Cloudflare Tunnel, Tailscale Funnel) in `docs/MCP.md` were **not tested**.
- `get_storage_report` gives totals, not per-project sizes.
- `httpx` and `httpx2` are both in the MCP image (the SDK uses `httpx2`; our client uses `httpx`).
- Not run on CI by choice (D-071). Nothing from M8 or M9 is pushed.

## Milestone 10 verification (2026-11-28)
Exit criterion (SPEC §15): *"§16.B passes; restart persistence verified."* **§16.B cannot pass here** (D-095); the rest is below.

### §16.B (extended), reported as it is
| Step | Result |
|---|---|
| 17 Same workflow with a remote model provider | **SKIPPED**: needs a hosted-model key. The provider code is covered by tests against a scripted server, but no real hosted provider was called. |
| 18 YouTube publish with approval | **Not built** (Milestone 7 skipped, D-072) |
| 19 Instagram Reel publish with approval | **Not built** (Milestone 7 skipped, D-072) |
| 20 Workflow through a remote MCP connector over HTTPS | **Not built / unverified**: needs OAuth (D-082) |

### §16.A steps this milestone owns
| Check | Result | How |
|---|---|---|
| **14 Retention dry run and cleanup respect leases** | **PASS** | 13 integration tests with real files and a real database: off by default; a dry run changes nothing (files, rows, audit); expired files go to the trash (still on disk, no longer served, the video says its files were removed, work needing them is refused); restore brings them back; after the trash period files and rows are gone but the video keeps its transcript; files leased by a queued job are skipped and reported, and free again when the job ends; a lapsed lease does not pin a file; per-project override; failed-job debris never touches the upload; orphan sweep keeps young files; quota warns once per level. **Mutation-checked**: removing the lease protection and the on/off switch each made the intended test fail. |
| **15 Restart persistence** | **PASS** | every container restarted: same totals (11 projects, 25 videos, 6 clips, same storage bytes), same sign-in, all healthy |
| Backup and restore | **PASS** | `scripts/restore_test.py` on the hardened stack: real project, uploaded and processed video, clip; backup; database, queue and media volumes **deleted**; fresh empty stack (checked); restore; same password signs in; project, video and clip back; **the video's bytes identical (sha256)**; totals match (10 projects, 24 videos, 6 clips; the run before it, 101 stored files); **a new video uploads and processes afterwards**; restore refuses without `--yes`; a corrupted backup is refused and changes nothing. `make backup` refuses while a job runs and can leave out media. |

### Hardening
| Check | Result | How |
|---|---|---|
| Every API operation classified and enforced | **PASS** | 5 matrix tests over all operations in the live OpenAPI: exactly 9 open to anyone, exactly 40 administrator-only, none crash; a signed-in stranger gets 403/404 on all 57 operations naming a project, video, clip, highlight, rule, run, job or token, with real ids and valid bodies; a viewer (and an editor who is only a project viewer) can read but change nothing. **Mutation-checked**: making everyone an owner, and ignoring the project role for writes, each failed the intended test. |
| Containers | **PASS** | verified on running containers: no capabilities, no new privileges, read-only root (writes to `/app` and `/etc` refused), non-root, process cap; the whole browser suite and the restore test pass on this stack |
| Headers, CORS, cookies, storage | **PASS** | browser tests: security headers on the app and the API, no nginx version, docs not published, no cross-origin access, refresh cookie httpOnly/SameSite=Strict/path-scoped, no credential in page storage |
| Dependency audit | **PASS (snapshot)** | `pip-audit` (backend with the speech extra, MCP package), `npm audit` (app production dependencies, test tooling): no known vulnerabilities on 2026-11-28 |
| Secrets in the repository and in logs | **PASS after fixes** | `scripts/check_secrets.py --logs`: 0 findings in 380 files and 2,797 log lines after the full browser suite. It first **found 73 log lines holding live signed media links and WebSocket tickets** (fixed, D-096). |
| Secret scanner and log redaction | **PASS** | unit tests: each pattern finds a real-looking secret and leaves ordinary text alone; redaction applies to messages, tracebacks and uvicorn's own loggers |

### Load test (`scripts/loadtest.py`), measured on this machine only
Machine: 4 CPUs, 15.7 GiB RAM, Linux 6.18, Docker 29.9.3, everything (including the load generator) on the same machine, single API process.
The API's per-IP rate limit was raised on the test stack (otherwise it answers 429; with the default 600 a minute it rejected ~13,000
requests in 15 s, which shows the limiter works but measures nothing else).

| Test | Result |
|---|---|
| 8 videos of 6 s, 640x360, uploaded at once, processed by the real workers | all 8 ready; first at 10.1 s, median 11.1 s, last 11.6 s (about 41 a minute). This is validation, a playable copy and a waveform: **no transcription**, which is far slower. |
| Reads, mix of 7 requests, 1 user | 93 answered/s; p50 9 ms, p95 18 ms, p99 29 ms |
| 4 users | 131/s; p50 28 ms, p95 53 ms, p99 81 ms |
| 16 users | 133/s; p50 109 ms, p95 216 ms, p99 298 ms |
| 32 users | 140/s; p50 188 ms, p95 497 ms, p99 706 ms, max 1.2 s |

Reading it: the API stops gaining throughput at about 130-140 requests a second (one process); more users only wait longer. **None
of this is a capacity plan**: a different machine, a shared load generator, video sizes and transcription would all change it. Nothing was
tested above 32 users, with long videos, with a GPU, or over many hours.

### Documentation
`docs/USER_GUIDE.md`, `docs/ADMIN_GUIDE.md`, `docs/CONFIGURATION.md` and `docs/openapi.json` (both generated from the code by
`scripts/gen_docs.py`), `docs/MCP.md` (earlier), `SECURITY.md` rewritten to what is actually checked, architecture section 22.

### Suites
Backend **586 passed, 26 skipped** (ruff, ruff format, `mypy --strict app` clean; migration 0009 up/down/up and `alembic check` clean).
Frontend **152 passed** (lint clean, build OK). MCP package **17 passed**. Browser suite, whole, fresh hardened stack:
**57 passed, 2 skipped** (the 1 GB upload needs `E2E_LARGE=1`; the highlights-reuse test skips when the 0.5B model returns no clips).
Skipped backend tests: Ollama, hosted-provider keys, S3 server.

### Found by the tests while building (all fixed)
- **A real upgrade bug:** rebuilding only the API (what `make up` does after `git pull`) left nginx answering **502** until restarted,
  because it resolved `api` once at start. nginx now re-resolves; verified by recreating only the API.
- 73 log lines held live signed links and tickets (D-096).
- The hardening itself broke the first backup script (root without capabilities cannot read files owned by the app); the backup and
  restore now run as the app user and stream the archive (the restore test caught it).
- Job leases were left behind after a job ended (an older test caught it): now released (D-099).
- The load test first measured the rate limiter instead of the API; the script now reports only answered requests and says when the limiter interfered.

### Known issues and gaps (M10)
- **Not built:** retention of transcripts and titles (D-093); a screen for a project's own lifetimes (API only); an audit-log screen;
  encrypted backups; scheduled backups (run `make backup` yourself or from cron); email notifications.
- **No independent security review**, no fuzzing beyond ffprobe validation (D-098). nginx's error log can print a signed link (D-096).
- **Load numbers are from one 4-core machine** with the generator on it; nothing above 32 concurrent users; no transcription under load.
- A backup taken while jobs run is refused unless forced; a forced one may hold a half-written file.
- Restore replaces everything; there is no partial restore of a single project.
- Not run on CI by choice (D-071). Nothing from M8, M9 or M10 is pushed.

## Milestone 11 verification (2026-11-29)
Exit criterion (SPEC §15): *"A live YouTube link and an OBS push each produce a clip while the stream is running."*
**The OBS half is verified with a stand-in; the YouTube half is NOT verified against YouTube** (D-100, D-107).

| Check | Result | How |
|---|---|---|
| OBS-style push produces a clip while streaming | **PASS (stand-in)** | integration test: real MediaMTX container, ffmpeg pushing RTMP, real live worker, real Celery worker; a 15 s cut is a ready video while the pusher is still running; then end; cut still works from the buffer; ended session refuses new publishers. **Real OBS was not run.** |
| Same, in a browser on the real compose stack | **PASS (stand-in)** | `e2e/tests/zz-live.spec.ts`: key shown once, status goes live, live transcript shows "quick brown" from espeak speech, "Last 30 seconds" makes a ready video with the stream still running, session ends; axe A/AA clean on 3 pages, no CSP errors. |
| Wrong key, unknown session, ended session, reader credentials | **PASS** | integration + 45 unit tests on `authorise` |
| Reconnect inside the grace period continues (new epoch folder), after it the session ends | **PASS** | integration test (grace 8 s) |
| Capacity limit (`LIVE_MAX_SESSIONS`), callback refuses proxy headers | **PASS** | integration test |
| Live link through yt-dlp | **PARTLY**: recorder run in the real ingest image against a **local** HLS live stream produced segments with correct times. The pytest version of this is **SKIPPED** here (yt-dlp is not in the test venv). | manual run, not a committed test |
| **Live link against real YouTube** | **SKIPPED / NOT VERIFIED** | needs a real live stream and outbound YouTube access; the UI labels the path "not verified against YouTube" |
| Security matrix with the new routes | **PASS** | `/live/auth` listed public (answers 403 on refusal), cut/create bodies added |
| Secrets in repo and logs | **PASS** | `check_secrets.py --logs`: 0 findings; targeted grep found no stream key and no worker read password in any container log |
| Backup/restore still works | **PASS** | `scripts/restore_test.py` on the stack with the live profile |

### Suites
Backend **634 passed, 28 skipped** (ruff, ruff format, `mypy --strict app` clean; migration 0010 up/down/up and `alembic check` clean).
Frontend **161 passed** (lint clean, build OK). MCP package **17 passed**. Browser: the new live test plus first-run and transcription ran on a fresh
stack (**12 run: 11 passed, then the live test passed on its own after I fixed a test-side `ffmpeg --version` check that had made it skip**). **The
whole browser suite was not rerun end to end after M11.** New backend skips: link-through-yt-dlp (no yt-dlp in the venv), real YouTube.

### Found by the tests while building (all fixed)
- Cut stage reported `buffer_gone`: my test pointed the worker and the cut at different folders.
- The auth callback raised on a client that hung up mid-request (500 in the log); now answers 400.
- A 401 on refusal made the security matrix treat the callback as protected; now 403.
- The viewer test caught `POST /projects/{id}/live` with an empty body reaching validation before the permission check in my matrix bodies; added valid bodies.
- MediaMTX's MoQ server tried to write a TLS key into the read-only root; switched off.
- The live e2e skipped silently because ffmpeg wants `-version`, not `--version`.

### Known issues and gaps (M11)
- **YouTube live links unverified.** Link sessions do not reconnect; a link that fails is reported with yt-dlp's classification only.
- **No automatic highlight suggestions during a stream; the whole stream is not saved; no RTMPS** (RTMP is unencrypted).
- CPU, RAM and GPU are not budgeted: only the session count is. Disk use per hour of stream is an estimate from the bitrate, not measured.
- The worker's read password is on ffmpeg's command line inside the live-worker container (visible to processes in that container only).
- The live transcript uses the `tiny` model by default and was checked on generated speech only; it can fall behind and skip ahead (it says so).
- A cut longer than 30 minutes is refused; a cut across a reconnect contains a gap and says so.
- Not run on CI by choice (D-071). **Nothing from M8–M11 is pushed.**
