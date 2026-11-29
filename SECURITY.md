# Security policy

## Reporting a vulnerability
Please **do not open a public issue** for security problems. Use GitHub's private vulnerability reporting
("Security" tab → "Report a vulnerability") on this repository. Include what you found, how to reproduce it,
and the version or commit. You will get an acknowledgement; there is no bounty program.

## Supported versions
Pre-release. Only the latest commit on the default branch is supported.

## What the project does today
Each line below is checked by an automated test or script unless it says otherwise.
- Passwords: Argon2id. Login errors do not reveal whether an email exists.
- Sessions: 15-minute access tokens kept in memory only; refresh tokens are random, stored hashed, rotated on every
  use, in an httpOnly `SameSite=Strict` cookie scoped to the sign-in path. Re-use of a rotated token revokes the whole session
  family. No credential is kept in page storage (browser test).
- Cookie-authenticated endpoints require a custom header (cross-site CSRF defence in addition to SameSite).
- Rate limits on login (per IP and per email), on the API overall, and per API token.
- Registration is closed; the first account is created through the setup wizard (serialized, one-time), later
  accounts only by admin invitation.
- **Every API operation is classified** (open to anyone / administrators only / any signed-in user) and a test fails when a new
  one is not; strangers and read-only members are checked against real data on every operation that names a project, video, clip,
  highlight, rule, run, job or token (`backend/tests/integration/test_security_matrix.py`).
- **API tokens** (for Claude/MCP): scoped, expiring, hashed at rest, limited to an allow-list of endpoints, rate limited, and every
  call audited. Deleting a project through a token needs a second, single-use confirmation that the API itself enforces.
- Secrets stay out of logs: tokens, signed media links, bearer headers and secret query parameters are redacted from every log
  line, and nginx logs paths without query strings. `scripts/check_secrets.py --logs` scans the repository and the running
  containers' logs (0 findings after the full browser suite). nginx's error log can still print a request line (DECISIONS D-096).
- Provider API keys and the webhook address are encrypted at rest (AES-GCM envelope); the API only ever returns a mask.
- Security headers on the app and the API (CSP, frame, referrer, content type, permissions policy; HSTS when `COOKIE_SECURE`),
  no nginx version, API docs off by default, no cross-origin access for other websites.
- Containers: the application containers run as a non-root user with **no Linux capabilities, no privilege escalation, a read-only
  root filesystem** and a process cap; only the web port is published (the optional MCP port is bound to localhost). Verified on
  the running containers. PostgreSQL and Valkey get no-new-privileges only (DECISIONS D-097).
- Uploads and links: ffprobe validation, extension and type allow-list, size limits, randomized storage keys, no user-controlled
  paths, ffmpeg and yt-dlp run with argument lists and time limits, link downloads go through a guard that refuses private and
  metadata addresses and re-checks every redirect.
- The API refuses to start without `APP_ENCRYPTION_KEY` and `APP_JWT_SECRET`.
- Dependency audit on 2026-11-28 (pip-audit on the backend and MCP package, npm audit on the app and the test tooling): no known
  vulnerabilities. This is a snapshot, not a promise; rerun it.

Live sessions (optional): MediaMTX asks the API before every publish and read; a stream key is a long random secret stored only as a
hash and shown once; the callback refuses proxy-forwarded requests and nginx hides it; only the live worker may read streams. **RTMP is
not encrypted**: a stream key sent across the internet can be read on the wire (the port is bound to 127.0.0.1 by default). Live buffer
folders are working files named by random ids.

## Operator responsibilities
- Serve over HTTPS and set `COOKIE_SECURE=true` for anything reachable beyond localhost.
- Keep `.env` private and back up `APP_ENCRYPTION_KEY` (losing it makes stored credentials unrecoverable).
- Keep `ENABLE_API_DOCS=false` on exposed instances.
- Behind a reverse proxy, make sure it overwrites (not appends to) `X-Forwarded-For`; the bundled nginx does.

## Known limitations
See `docs/PROGRESS.md` ("Known issues") and DECISIONS D-096 to D-098. The project has had **no independent security review or
penetration test**, and the upload and media parsers have not been fuzzed beyond ffprobe validation. Backups are not encrypted: keep
them as safe as the data. The audit log has no screen yet.
