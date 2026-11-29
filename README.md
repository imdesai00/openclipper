# OpenClipper

Self-hosted, open-source AI video clipping: long recordings → short captioned clips, fully local
(faster-whisper + Ollama) or with your own API keys, drivable from Claude via MCP.

> **Status: Milestone 11 of 11 (Milestone 7, publishing, is deliberately not built).** What works today: setup wizard, invite-only users, projects, resumable video
> uploads (multi-GB, survive dropped connections), direct video links, a browser-playable proxy, waveform and
> thumbnail, live progress, and an AI settings page (local models through the included Ollama, or your own API keys, with encrypted keys, usage and cost tracking), and **transcription** (local speech recognition with word timings, an editable transcript with version history, SRT/VTT/TXT export; audio-only files work too). and **highlight detection** (a language model of your choice suggests clips; each clip is a real stretch of the transcript, with scene cuts and audio energy as extra signals). and a **clip editor** (trim, 9:16 / 1:1 / 16:9 with a manual crop box and pan keyframes, burned-in captions from one template, a real render with loudness normalisation and automatic quality checks, MP4 download, titles and descriptions per platform). and **automation** (rules that transcribe, find highlights, make clips, write titles and render by themselves, then wait for your approval; spend limits, a daily clip limit, an emergency pause, in-app notifications and an optional webhook). and an **MCP server** so Claude can run the workflow for you with a scoped API token (stdio and HTTP; see [`docs/MCP.md`](docs/MCP.md)). Storage cleanup (off until you switch it on, with a trash and restore), backup and restore, and hardened containers are in. **There is no publishing, no OAuth for Claude custom connectors, no automatic face tracking, no intro/outro, logo or music, and no translation yet.**
> Progress and known gaps: [`docs/PROGRESS.md`](docs/PROGRESS.md).

## Quick start (CPU-only, no accounts needed)
```bash
git clone <this repo> && cd openclipper
make up            # creates .env with fresh secrets, builds, starts, waits until every service is healthy
```
Open <http://localhost:8080> and create the admin account. Back up `APP_ENCRYPTION_KEY` from `.env`.

For anything other than `localhost`, serve it over HTTPS and set `COOKIE_SECURE=true` in `.env`.
Behind a TLS-inspecting proxy, pass your CA to the build with `docker build --secret id=extra_ca,src=ca.pem`.

## AI models
Open **AI** in the sidebar, add *Ollama (included)*, download a model, and pick it for each job. Nothing is sent to an
online service unless you switch the mode away from *Local only*. Hosted providers (OpenRouter, OpenAI, Anthropic, Gemini,
Groq, or any OpenAI-compatible server) need your own API key; keys are stored encrypted and shown only as `sk-…abcd`.
Note that the hosted providers' adapters have not yet been run against the live services (see `docs/PROGRESS.md`).

## Transcription
Runs on this machine with faster-whisper in the `worker-asr` service; nothing is sent anywhere. Open **Settings**, pick a
model under *Speech recognition* and press Download (the first time only; `small`, the default, is about 465 MB). Then open
any video or audio file and press **Transcribe**. Re-requesting the same settings reuses the existing transcript, and so does
uploading the same file again.

Measured on a 4-core 2.1 GHz CPU (generated speech, so real voices will be harder): `tiny` 0.06, `base` 0.10 and `small` 0.21
seconds of processing per second of audio. Details and limits: [`docs/PROGRESS.md`](docs/PROGRESS.md). To measure your own
machine: `cd backend && PYTHONPATH=. uv run --extra asr python ../scripts/bench_asr.py`. No speaker labelling yet. GPU is
untested.

## Highlights
Open a transcribed video and press **Find highlights**. Describe what you want, or leave it empty. A model only *points at*
transcript segments; the times and the quoted text always come from your stored transcript, so a clip can never contain words
that were not said. Anything the model invents (a segment it was never shown, a backwards range) is dropped and counted on the
page. Choose the model under **AI** (the included Ollama works).

Be realistic about small local models: in our test runs the 0.5B model named segments that do not exist for 61% of its
candidates (all refused) and rates almost everything 100. It works as a plumbing test, not as an editor. Use a bigger local model or a hosted one for real use. Measured
details: [`docs/PROGRESS.md`](docs/PROGRESS.md). The score is labelled "AI relevance score, not an engagement prediction".


## Clips
Make a clip from a time range or from a highlight (**Open in editor**). Every save is a new, immutable version. Pick a shape,
move the crop box, choose a caption template, then **Render the final clip**: one ffmpeg run crops, burns the captions in,
normalises the loudness to -14 LUFS and writes an MP4, and a set of checks (picture, sound, size, length, loudness, black
frames, silence, captions inside the frame) reports what it found. A failed check is shown to you and does not block the
download. **Make a quick preview** renders a small, fast version first.

The captions you see while editing are drawn in the browser and are an approximation; the server-compiled preview and the
render use the same code. Titles and descriptions are written by the model you chose under **AI**, one request per platform,
checked against that platform's limits. Treat the limits as unverified: the official pages could not be read when they were
recorded ([`docs/DECISIONS.md`](docs/DECISIONS.md) D-064). Nothing is published anywhere.

## Automation
Under a project, **Automation** holds rules. A rule can start by itself when a video finishes processing (or on a schedule), or only
when you press **Run on this video**. It can transcribe, find highlights, make up to N clips above a score you set, write titles
and descriptions, and render them, then it **stops and waits for your approval**. Approving records the decision; nothing is
published, because publishing is not built. A video that already has a transcript keeps it.

Admins get **Settings > Automation**: an emergency pause (stops everything and cancels work in progress), spend caps per day and
month, how many runs may go at once, and an optional webhook that is sent failures and stops. Be aware of what the caps are: they
are checked **between steps**, so one step can go past a cap; a hosted model with no known price cannot be counted, so with a cap
set it stops the run until you add its price. Details: [`docs/DECISIONS.md`](docs/DECISIONS.md) D-077 to D-081.
Automation looks for new videos about every 20 seconds.

## Claude (MCP)
Make a token under **API tokens**, then follow [`docs/MCP.md`](docs/MCP.md) to connect Claude Desktop (stdio) or start the optional
HTTP server (`docker compose --profile mcp up -d mcp`). A token acts as you, with only the permissions you tick, can reach only the
workflow (not accounts, keys or settings), lasts at most a year, and every call is recorded. Deleting a project through Claude always
takes two steps. **Not verified here:** Claude Desktop itself (the server is tested with the MCP SDK's own client) and Claude custom
connectors, which need OAuth that OpenClipper does not have.

## Optional: add videos from YouTube links
Off by default. Start the extra service with `docker compose --profile ingest up -d`, then switch it on under
**Settings**. Read the warning there first: downloading from YouTube can break its terms of service. It works best
from a home internet connection; on a server you will usually hit YouTube's bot check. Uploading a file always works.

## Optional: live streams (OBS or a live link)
Off by default. Start the extra services with `docker compose --profile live up -d`. In a project open **Live**, create a session and
paste the server and one-time stream key into OBS (Settings, Stream, Custom; keyframe interval 2 s). OpenClipper keeps a rolling buffer
(2 hours by default), shows a live transcript, and lets you cut "the last 30 seconds / minute / 5 minutes" into a normal video while the
stream keeps running. The whole stream is not saved. The RTMP port is only open on this machine unless you set `RTMP_BIND`; RTMP is not
encrypted. A live **link** needs the link-download switch and is **not verified against YouTube**.

## Documentation
- **Using it:** [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) · **Running it:** [`docs/ADMIN_GUIDE.md`](docs/ADMIN_GUIDE.md)
  (install, upgrade, backup and restore, storage, security, troubleshooting) · all settings: [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md)
  · Claude: [`docs/MCP.md`](docs/MCP.md) · API schema: [`docs/openapi.json`](docs/openapi.json)
- Spec: [`docs/SPEC.md`](docs/SPEC.md) · Architecture: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- Decisions and verified platform facts: [`docs/DECISIONS.md`](docs/DECISIONS.md)
- Security: [`SECURITY.md`](SECURITY.md) · Contributing: [`CONTRIBUTING.md`](CONTRIBUTING.md)
- Licenses: AGPL-3.0-only ([`LICENSE`](LICENSE)); dependencies in [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md)

## Responsibility
OpenClipper is for footage you own or are licensed to use. Features that fetch media from links are optional,
off by default, and may violate a platform's terms of service; responsibility lies with the person using them.
