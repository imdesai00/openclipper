# OpenClipper administrator guide

For whoever installs and looks after an OpenClipper. What was *measured* about performance and what was *tested* about safety is in
[`PROGRESS.md`](PROGRESS.md); this guide says how to run it.

## 1. Requirements
Docker with the compose plugin, and enough RAM and disk for your videos. It runs on a CPU-only machine; a GPU is never required.
Speech recognition and the local AI model are the slow parts. The numbers measured on one test machine are in `PROGRESS.md`
(Milestone 10, load test); **they are not a sizing guide for yours.**

## 2. Install
```bash
git clone <your copy of the repository> openclipper && cd openclipper
make env          # creates .env with generated secrets; never overwrites an existing one
make up           # builds and starts everything, waits until healthy
```
Open `http://localhost:8080` (change `HTTP_PORT` in `.env`) and complete the setup wizard. Optional parts:
`docker compose --profile ingest up -d` (YouTube link downloads, then enable them in Settings),
`docker compose --profile mcp up -d mcp` (Claude, see `MCP.md`). Choose an AI model under **AI** (the included Ollama can download
one; a hosted provider needs your own key).

**Serving beyond your own machine:** put HTTPS in front of port 8080, set `COOKIE_SECURE=true`, keep `ENABLE_API_DOCS=false`,
and make the proxy overwrite (not append to) `X-Forwarded-For`. All settings: [`CONFIGURATION.md`](CONFIGURATION.md).

## 3. Upgrade
```bash
make backup                      # first. Always.
git pull && make up              # rebuilds; database migrations run automatically on start
```
Migrations are forward-only and are never edited once released. To go back, restore the backup you took.

## 4. Backup and restore
```bash
make backup                      # database + media -> ./backups/openclipper-<time>/   (NO_MEDIA=1 for the database only)
make restore BACKUP=backups/openclipper-<time> YES=1
```
- A backup is a folder: `db.dump`, `storage.tar`, `manifest.json`, `SHA256SUMS`. Copy it somewhere off this machine.
- **`.env` is deliberately not in it.** It holds `APP_ENCRYPTION_KEY`, which decrypts stored AI keys and the webhook address. Keep a
  copy of `.env` somewhere safe, separately. Without the same key a restore still works but those secrets must be entered again.
- `make backup` refuses while jobs are running (a half-written file would be copied); `FORCE=1` overrides.
- `make restore` checks the checksums first, **replaces** the current database and media, clears the job queue, restarts, and runs
  migrations (so a backup from an older version works). It refuses without `YES=1`.
- **The restore test**: `make restore-test` makes real data, backs up, *destroys the data of the running stack*, restores, and checks
  that the same sign-in works and a video's bytes are identical. Run it on a test stack, never one you care about. It was run for
  Milestone 10; the result is in `PROGRESS.md`.

## 5. Storage and retention
**Storage** (admin) shows usage by kind and project and the rules. **Nothing is deleted automatically until you tick
*Clean up automatically*.** The suggested lifetimes are 1 day (temporary files), 7 days (failed jobs, source videos), 30 days (clips,
thumbnails). Expired files go to a trash for the chosen number of days (default 7), then are removed for good. *Preview* shows exactly
what would happen and changes nothing; *Remove now* asks for confirmation. Files a running job needs are never touched. A project
owner can set shorter or longer lifetimes for their project through the API (`PUT /projects/{id}/retention`; there is no screen for
it). A storage limit warns at 80% and 95% (in the app and, if configured, the webhook); it does not block uploads. *Stray files*
finds files nothing refers to (only ones older than a day) and records whose file is gone. **Not covered:** deleting transcripts and
titles after N days (not built, see `DECISIONS.md` D-093).

## 6. Automation limits and notifications
**Settings > Automation**: the emergency pause, spend caps (checked *between* steps, so one step can overshoot; an unpriced hosted
model stops a capped run), how many runs at once, and a webhook for failures. The webhook address is a secret: stored encrypted,
shown only as a mask.

## 7. API tokens
People make their own under **API tokens**: scoped (read / write / delete), expiring (at most a year), able to reach only the workflow,
audited, rate limited. An administrator cannot read other people's tokens; deactivating a user ends theirs.

## 8. Security
What is enforced and how it is checked is in [`../SECURITY.md`](../SECURITY.md). To re-check yourself:
```bash
python3 scripts/check_secrets.py --logs     # secrets in the repository and in the running containers' logs
```
and the test suite includes a matrix that exercises every API operation as a stranger, a viewer and a normal user.

## 9. Monitoring and troubleshooting
- `docker compose ps` and `make logs`. Logs are JSON, one object per line, with a request id; secrets and signed links are redacted.
- A video stuck *processing*: stuck jobs are found and re-queued automatically. *Failed* shows the reason; *Retry*.
- *"The transcription service is not running"*: start `worker-asr`. *"No model configured"*: choose one under **AI**.
- Out of disk: see Storage; the trash still occupies disk until removed for good.
- Rendering captions looks wrong: the image installs its own fonts (Liberation, DejaVu); a different ffmpeg/libass changes caption
  sizes (an automated test re-measures them).

## 10. Not provided
Publishing (YouTube/Instagram), OAuth for Claude custom connectors, email notifications, a GPU build, an audit-log screen, live
streams (Milestone 11). See `PROGRESS.md`.
