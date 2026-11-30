# OpenClipper — Architecture (v1.1, updated in Milestone 1)

> Status: **approved at Milestone 0.** Milestone 1 implemented the skeleton, auth and compose stack (see "As built in M1" at the end). Decisions D-002…D-019 are accepted (see `DECISIONS.md`). Where the SPEC and this file differ, this file plus DECISIONS win.

**Changes vs SPEC:** yt-dlp ingestion is an optional compose profile `ingest`, off by default (D-010). Upload (tus) is the default path.

## 1. System overview

```
                         ┌──────────────┐
  Browser (Angular) ───▶ │  frontend    │ nginx: static app + reverse proxy /api, /ws, /files (tus)
                         └──────┬───────┘
                                │ internal network
     Claude Desktop (stdio) ┐   ▼
     Claude remote (HTTPS) ─┼─▶ mcp ──REST(scoped token)──▶ api (FastAPI)
                            ┘                               │  │   ▲ Redis pub/sub (progress)
                                                            │  ▼   │
                                   postgres ◀──────────── services ── redis (broker + results + events)
                                                            │
             ┌──────────────┬──────────────┬────────────────┼──────────────┬───────────────┐
             ▼              ▼              ▼                ▼              ▼               ▼
        worker-default  worker-media   worker-asr      worker-llm    worker-publish   ingest-worker
        (orchestration) (FFmpeg, scene, (faster-whisper,(Ollama/remote (YT/IG upload)  (yt-dlp, Deno,
                         reframe)       WhisperX opt)  providers)                      PO-token sidecar)
                                                            │
                                                         ollama            beat (Celery scheduler)
                         storage: LocalFilesystem volume | S3-compatible (profile `s3`)
       profile `live` (V2): mediamtx + live-worker (long-running process, not Celery)
```

Key properties:
- **Stateless API**, heavy work in Celery workers on dedicated queues: `default`, `media`, `asr`, `llm`, `publish`, `ingest`.
- **One image per runtime family**, many services: `backend` image runs `api`, `beat`, `worker-default`, `worker-media`, `worker-llm`, `worker-publish` with different commands. `asr` gets its own image (CTranslate2/torch weight). `ingest` gets its own image (yt-dlp + Deno, auto-updated, isolated credentials).
- **Small-hardware mode (D-004)**: a single `worker-all` service consuming every queue, for 4-core/16 GB machines. 

## 2. Backend layout (hexagonal)

```
backend/
  app/
    domain/          # entities, value objects, state machines (pure Python, no I/O)
    ports/           # Protocols: VideoSourceProvider, StorageBackend, TranscriptionEngine,
                     #   DiarizationEngine, LLMProvider, PublishingAdapter, Notifier, Clock
    services/        # application services = the ONLY business logic (used by REST, Celery, MCP)
    pipeline/
      stages/        # one module per stage: validate, ingest, probe, extract_audio, asr_prep,
                     #   transcribe, align, diarize, scenes, highlight_map, highlight_reduce,
                     #   cut, reframe, subtitles, captions_render, loudnorm, thumbnail, qc, export
      runner.py      # checkpointing, idempotency keys, leases, progress events
    adapters/
      storage/       # local_fs.py, s3.py
      sources/       # ytdlp.py, upload_tus.py, direct_url.py, youtube_api.py, (rtmp.py V2), stubs
      asr/           # faster_whisper.py, whisperx.py
      llm/           # ollama.py, openai_compat.py (OpenRouter, Groq, custom), openai.py,
                     #   anthropic.py, gemini.py
      publishing/    # youtube.py, instagram.py, tiktok_stub.py
      notify/        # in_app.py, (email/webhook per decision)
      media/         # ffmpeg.py (arg-list runner w/ timeouts), ffprobe.py, scenedetect.py, faces.py
    api/v1/          # FastAPI routers: thin, call services only
    ws/              # WebSocket hub subscribing to Redis pub/sub
    tasks/           # Celery task wrappers: thin, call services/pipeline only
    db/              # SQLAlchemy models, session, Alembic env
    security/        # argon2id, JWT, refresh rotation, crypto (AES-GCM envelope), SSRF guard
    config.py        # pydantic-settings; refuses to start without APP_ENCRYPTION_KEY
  migrations/
  tests/{unit,integration,external,e2e-fixtures}/
mcp/                 # separate package; REST client + MCP SDK; no DB access
frontend/            # Angular workspace
ingest/              # ingest-worker image (yt-dlp updater + Celery `ingest` queue consumer)
deploy/              # compose files, nginx conf, mediamtx conf
docs/
```

## 3. Job & pipeline model

- `processing_jobs` = one user-visible job (e.g. "analyze source"). `job_stages` = one row per stage with `status`, `params_hash`, `output_asset_id`, `attempts`, `heartbeat_at`, `error_code`, `error_message`.
- Idempotency key: `(source_id, stage, params_hash)`. Runner checks for a `succeeded` stage with matching key and a still-existing output asset → skip.
- Orchestration with Celery chains built by `services/jobs.py`; each stage task re-reads state from DB (no large payloads through the broker).
- Leases: runner takes `asset_leases` on inputs before a stage and releases on completion; retention never deletes leased assets.
- Recovery: beat task moves `running` stages with stale heartbeat back to `queued`.
- Progress: stages publish `{job_id, stage, pct, msg}` to Redis channel `jobs:{user_id}`; API WS hub forwards to authenticated sockets.

## 4. Highlight detection (SPEC §6.E)

1. Window transcript by token budget derived from the model's context length (provider metadata → configured fallback) minus prompt + output reserve; overlap ~15%.
2. Map: per window, prompt with segment IDs (`[s0412] text…`); LLM returns JSON `{candidates:[{start_segment_id,end_segment_id,category,hook,title,score,explanation,standalone,confidence}]}`. JSON-schema/tool mode where supported, else validate + ≤2 repair retries, then visible failure.
3. Server maps IDs → word timestamps; unknown IDs are rejected (prevents invented timestamps).
4. Snap to sentence boundaries; enforce min/max duration + padding.
5. Text always re-derived from stored transcript.
6. Reduce: dedupe overlaps (keep stronger), weighted ranking (weights in `settings`).

## 5. Captions

`caption_templates.style` (JSONB, versioned schema) → `compile_css()` for editor preview and `compile_ass()` for libass render. Golden tests render both and compare layout boxes within tolerance.

## 6. Storage

`StorageBackend` port: `put_stream, get_stream, presign_or_local_url, delete, exists, stat, list_prefix`. Keys: `{project_id}/{kind}/{uuid}.{ext}`. Media served to the browser via short-lived signed URLs (S3) or an authenticated API route with Range support (local FS).
Self-hosted S3 for profile `s3`: SeaweedFS (D-006).

## 7. Auth

Setup wizard → first admin. Invite-only. Argon2id. Access JWT (15 min) in memory; refresh token (rotating, reuse detection, family revocation) in httpOnly SameSite=Strict cookie. API tokens (hashed, scoped `read|write|publish|delete`) for MCP. Authorization checked in services via project membership, not only in routers.
Tenancy: small team, invite-only (D-003).

## 8. Data model (ERD outline)

```
users 1─* user_sessions, api_tokens, audit_logs, notifications
users *─* projects  (project_members: role)
projects 1─* video_sources 1─1 source_permissions
video_sources 1─* media_assets (original, proxy, audio, waveform, clip renders, thumbnails)
video_sources 1─* processing_jobs 1─* job_stages ─0..1 media_assets(output)
video_sources 1─* transcripts(versioned) 1─* transcript_segments 1─* transcript_words ─*1 speakers
transcripts 1─* highlight_candidates ─0..1 clips 1─* clip_versions ─* caption_templates
ai_providers 1─* ai_models;  ai_providers 1─1 encrypted_credentials;  ai_usage_logs → ai_models, jobs
price_table → ai_models
social_accounts(encrypted tokens) 1─* publishing_jobs ─* clip_versions; publishing_history
automation_rules 1─* automation_runs
retention_policies (global | per project);  asset_leases → media_assets, processing_jobs
settings (key/value JSONB, scoped global|project)
```
Full column-level ERD to be produced after decisions are approved.

## 9. API plan

`/api/v1/{auth, setup, dashboard, projects, sources, uploads(tus), jobs, transcripts, highlights, clips, editor, captions, templates, providers, models, usage, publishing, social-accounts, automation, storage, retention, settings, audit, health}`; WS `/ws/jobs`, `/ws/live`. Error envelope `{code, message, details, request_id}`, cursor pagination. Endpoint-level table to follow in this doc after approval.

## 10. Deployment

`docker-compose.yml` (core, CPU) + `docker-compose.gpu.yml` overlay + profiles `live`, `s3`, `potoken`. Only `frontend` (and optionally `mcp`) publish ports. Multi-stage, non-root images, health checks, `depends_on: service_healthy`, resource limits, named volumes for DB, storage, model caches.

## 11. Top risks (ranked)

| # | Risk | Impact | Mitigation |
|---|---|---|---|
| 1 | Local LLM (CPU, small model) produces poor highlights | Kills differentiator #1 | Benchmark spike in M0/M5 before committing; strong heuristics + reduce step; clear "use bigger model" guidance |
| 2 | yt-dlp breakage / IP blocking (esp. datacenter IPs, CI) | Primary UX fails | Upload path always works; ingest isolated; auto-update; tests SKIPPED with reason when blocked |
| 3 | Downloader vs Google's API audit: policies list downloading as unauthorized (confirmed) | Public YouTube uploads may stay locked private | Optional `ingest` profile, off by default (D-010). Reduces the risk, does not remove it |
| 4 | Scope: 11 milestones of large surface area | Never ships | Strict MVP gate; one milestone per session; cut list in DECISIONS |
| 5 | Editor (timeline, waveform, crop keyframes) complexity in Angular | Slow M6 | Build server-rendered preview first; keep timeline custom-but-minimal |
| 6 | RAM on 16 GB CPU box (Ollama 7–8B + whisper + Postgres + workers) | OOM | Concurrency limits per queue; ASR and LLM never run concurrently in small mode |
| 7 | Remote MCP OAuth server is its own project | M9 slips | stdio first; remote MCP can slip to M10 |

## 12. Column-level data model (v1)

All tables: `id uuid PK (v7)`, `created_at`, `updated_at` unless noted. FK = indexed. `ON DELETE`: C = cascade, R = restrict, N = set null.

| Table | Key columns |
|---|---|
| users | email (uniq), password_hash (argon2id), role enum(admin,editor,viewer), is_active, last_login_at |
| user_sessions | user_id→users C, refresh_hash, family_id, replaced_by, expires_at, revoked_at, ip, user_agent |
| api_tokens | user_id→users C, name, token_hash, scopes text[], last_used_at, expires_at, revoked_at |
| projects | name, owner_id→users R, retention_override jsonb null, deleted_at |
| project_members | project_id→projects C, user_id→users C, role; uniq(project_id,user_id) |
| video_sources | project_id→projects C, kind enum(upload,direct_url,ytdlp,youtube_api,rtmp), origin_url, title, status enum, duration_s, original_asset_id→media_assets N, proxy_asset_id→media_assets N, waveform_asset_id→media_assets N, media_hash, meta jsonb, created_by→users R |
| source_permissions | source_id→video_sources C (uniq), user_id→users R, attested_at, statement_text |
| media_assets | project_id→projects C, kind enum(original,proxy,audio,waveform,clip_render,thumbnail,subtitle,temp), storage_backend, storage_key (uniq), size_bytes, sha256, mime, duration_s, width, height, expires_at, deleted_at |
| asset_leases | asset_id→media_assets C, job_id→processing_jobs C, expires_at |
| processing_jobs | project_id→projects C, source_id→video_sources C null, kind, status enum(queued,running,succeeded,failed,cancelled), requested_by→users N, params jsonb, error_code, error_message, heartbeat_at |
| job_stages | job_id→processing_jobs C, stage, params_hash, status, attempts, output_asset_id→media_assets N, started_at, finished_at, error_code, error_message; uniq(job_id,stage); index(source via job, stage, params_hash) |
| transcripts | source_id→video_sources C, version int, engine, model, language, cache_key (source_media_hash+engine+model+language), is_current, edited_by→users N |
| speakers | transcript_id→transcripts C, label, display_name |
| transcript_segments | transcript_id→transcripts C, idx int, start_ms, end_ms, text, speaker_id→speakers N; uniq(transcript_id,idx) |
| transcript_words | segment_id→transcript_segments C, idx, start_ms, end_ms, text, confidence |
| highlight_candidates | source_id→video_sources C, transcript_id→transcripts R, start_segment_idx, end_segment_idx, start_ms, end_ms, category, hook, title, score, explanation, standalone_note, confidence, provider, model, raw jsonb, status enum(new,accepted,rejected) |
| clips | project_id→projects C, source_id→video_sources C, candidate_id→highlight_candidates N, current_version_id→clip_versions N, status |
| clip_versions | clip_id→clips C, version int, start_ms, end_ms, aspect, crop jsonb, caption_template_id→caption_templates N, caption_overrides jsonb, audio jsonb, branding jsonb, render_asset_id→media_assets N, thumbnail_asset_id→media_assets N, qc_report jsonb, created_by→users N |
| clip_metadata | clip_version_id→clip_versions C, platform enum(generic,youtube,instagram), title, hook, description, short_description, hashtags text[], tags text[], thumbnail_text, audience; uniq(version,platform) |
| caption_templates | name, schema_version, style jsonb, is_builtin, owner_id→users N |
| ai_providers | kind enum(ollama,openrouter,openai,anthropic,gemini,groq,openai_compat), name, base_url, enabled, mode enum(local,remote), rate_limit jsonb |
| encrypted_credentials | provider_id→providers C (uniq) or social_account_id→social_accounts C, ciphertext, wrapped_dek, key_version, mask |
| ai_models | provider_id→ai_providers C, model_id, context_length, supports_json_schema, is_free, discovered_at, enabled |
| task_model_routes | task enum(highlight,metadata,translation,captions_cleanup), model_id→ai_models R, fallback_order int |
| price_table | model_id→ai_models C, input_per_mtok, output_per_mtok, source enum(provider,user), currency |
| ai_usage_logs | model_id→ai_models N, job_id→processing_jobs N, task, tokens_in, tokens_out, cost_est, latency_ms, status, error |
| social_accounts | project_id→projects C, platform enum(youtube,instagram), external_id, display_name, auto_publish_opt_in, needs_reauth, token_expires_at |
| publishing_jobs | clip_version_id→clip_versions R, account_id→social_accounts R, state enum(draft,approved,scheduled,uploading,processing,awaiting_confirmation,published,failed,cancelled), scheduled_at, dedupe_hash (uniq unless override), platform_container_id, error_code, error_message, approved_by→users N |
| publishing_history | publishing_job_id→publishing_jobs R, platform_post_id, url, confirmed_at |
| automation_rules | project_id→projects C, trigger jsonb, steps jsonb, mode enum(manual,semi,auto), enabled, limits jsonb |
| automation_runs | rule_id→automation_rules C, status, started_at, finished_at, summary jsonb |
| retention_policies | scope enum(global,project), project_id null, kind→asset kind, ttl_days |
| audit_logs | actor_id→users N, actor_kind enum(user,mcp,system), action, target_type, target_id, details jsonb, ip, request_id (no updated_at) |
| notifications | user_id→users C, kind, payload jsonb, read_at |
| settings | scope, project_id null, key, value jsonb; uniq(scope,project_id,key) |
| mcp_confirmations | token_hash, user_id, action, payload_hash, expires_at, used_at |

Added vs SPEC list: `clip_metadata`, `task_model_routes`, `mcp_confirmations` (needed for per-platform metadata, per-task routing, two-step confirmation).

## 13. REST endpoint plan (/api/v1)

| Area | Endpoints | Min role |
|---|---|---|
| setup/auth | GET setup/status; POST setup/admin (only when no users); POST auth/login, refresh, logout; GET auth/me; POST users/invite (admin); API tokens CRUD | public / any / admin |
| projects | CRUD; members CRUD | viewer read, editor write, owner delete |
| sources | POST (url+attestation) ; GET list/detail; DELETE; POST uploads via tus at `/files/` (hook creates source) | editor |
| jobs | POST sources/{id}/analyze; GET jobs, jobs/{id}; POST jobs/{id}/retry, cancel | editor |
| transcripts | GET; PATCH segments/words (new version); POST regenerate?force | editor |
| highlights | POST find (prompt, count, duration); GET list; PATCH accept/reject | editor |
| clips | CRUD; POST versions; POST preview-render; POST render; GET download (Range) | editor |
| captions/templates | templates CRUD; POST captions/generate; GET export srt/vtt | editor |
| metadata | POST generate (per platform); PATCH | editor |
| providers/models | providers CRUD, POST test, POST discover; models list/patch; routes PUT; GET usage | admin |
| publishing | accounts: OAuth start/callback/disconnect; jobs: create, approve, schedule, cancel, list | editor / publish |
| automation | rules CRUD; POST pause-all; runs list | admin/editor |
| storage/retention | GET report; policies PUT; POST cleanup?dry_run | admin |
| dashboard, settings, audit, health | GET dashboard; settings CRUD; GET audit; GET health/live, health/ready | any / admin |
| WS | /ws/jobs (auth via ticket), /ws/live (V2) | any |

Error envelope `{code,message,details,request_id}`; cursor pagination `?cursor=&limit=`.

## 14. As built in Milestone 1

Services in `docker-compose.yml` today: `postgres`, `redis` (Valkey, D-016), `migrate` (one-shot `alembic upgrade head`),
`api`, `worker-default` (queue `default` only), `beat`, `frontend` (nginx; the only published port).
Not built yet and therefore not in compose: other workers, ollama, mcp, ingest, live, s3.
All six long-running services have health checks; `api` readiness checks the database, the migration revision
(must equal Alembic head) and Redis.

Backend layout actually present: `app/{config,ids,errors,logging_setup,main,asgi}.py`, `app/db/{base,session,models/auth}.py`,
`app/security/{passwords,tokens,ratelimit}.py`, `app/services/{auth,users,audit}.py`, `app/schemas/`, `app/api/{deps,v1/*}.py`,
`app/tasks/{celery_app,system}.py`. Routers call services only. Celery has all six queues declared
(`default, media, asr, llm, publish, ingest`); only `default` has a consumer.
Beat runs one real job: purge of long-expired refresh sessions.

Frontend: Angular 22, standalone + signals, feature folders `core/` and `features/{auth,shell,dashboard,users}`.
The dashboard intentionally shows no totals until there is real data to count (SPEC §6.A).

nginx lessons recorded here so they are not repeated: (1) `add_header` inside a `location` replaces inherited
server-level headers, so security headers live in `security-headers.conf` included by each static location;
(2) Angular's critical-CSS inlining adds an inline script that a `script-src 'self'` CSP blocks, so it is disabled
(`inlineCritical: false`) and the theme bootstrap is an external file; (3) regexes containing `{}` must be quoted.

## 15. As built in Milestone 2

**Services added:** `worker-media` (queue `media`, concurrency 1, ffmpeg in the image), shared `appdata` volume
(`/data/{storage,staging,scratch}`), optional profile `ingest` → `ingest-worker` (queue `ingest`; image target `ingest` adds
yt-dlp, Deno, uv; `ytdlplib` volume for self-updates). The default build target is `runtime`.

**New backend modules:** `ports/storage.py`; `adapters/storage/{local_fs,s3,keys}.py`; `adapters/media/{ffprobe,ffmpeg}.py`;
`adapters/sources/{direct_url,youtube_url,ytdlp,ytdlp_update}.py`; `security/{ssrf,media_tokens}.py`;
`pipeline/{types,registry,runner}.py` and `pipeline/stages/{download,validate,proxy,waveform,thumbnail}.py`;
`services/{access,projects,sources,jobs,uploads,events,recovery,dashboard,ingest_settings,storage}.py`;
`ws/hub.py`; `tasks/{pipeline,dispatch,ingest_hooks}.py`; routers `projects, sources(+jobs), uploads (tus), media, features, dashboard, ws`.

**Tables added (migration 0002):** `projects, project_members, video_sources, source_permissions, media_assets, processing_jobs,
job_stages, asset_leases, uploads`.

**Request flow for an upload:** browser (tus-js-client) → nginx (streams, no buffering) → API appends to a staging file →
on the last byte the file moves into the storage backend, a `video_sources` row + attestation + job are created, and the
stage chain is dispatched → `worker-media` runs validate → proxy → waveform → thumbnail, publishing progress to Redis →
the API's hub pushes it over `/ws/jobs` to members of the project.

**API additions:** `projects` CRUD + members, `projects/{id}/sources` (+ `/link`), `sources/{id}` (+ reprocess, delete),
`jobs/{id}` (+ retry, cancel), `uploads` (tus), `media/{asset}?t=` (Range), `features`, `settings/ingest`, `dashboard`,
`ws/ticket` + `WS /ws/jobs`.

## 16. As built in Milestone 3

**Services added:** `ollama` (pinned 0.40.18; `ollamadata` volume). The API reaches it at `http://ollama:11434`
(`OLLAMA_BASE_URL`). No worker service yet: LLM calls are made by the API for admin tests and, from Milestone 5, by workers on the `llm` queue.

**New backend modules:** `ports/llm.py`; `adapters/llm/{http,ollama,openai_compat,anthropic,gemini,factory}.py`;
`security/crypto.py` (envelope vault); `services/{ai_providers,ai_config,llm}.py`; `schemas/ai.py`; `api/v1/ai.py`; `cli.py`;
`db/models/ai.py`.

**Tables added (migration 0003):** `ai_providers, encrypted_credentials, ai_models, price_table, task_model_routes, ai_usage_logs`.
The mode lives in `settings` (key `ai`).

**One call, step by step (`LLMService.complete`):** resolve the task's route (or one explicit model) -> drop entries blocked by
mode / disabled provider / disabled model -> for each remaining model: breaker open? provider rpm exceeded? otherwise up to 3
attempts with backoff -> on success validate against the schema if one was requested, repairing up to twice -> every attempt is
logged with tokens, latency, estimated cost and error -> on failure move to the next model -> if none worked raise one error that
lists all attempts.

**API additions (admin only):** `providers` (CRUD, credential, test, discover, pull/stream), `providers/presets`, `models`
(+ enable, price), `ai/mode`, `ai/routes`, `ai/test-prompt`, `usage`.

**UI:** `/ai` with tabs Providers and models, Routing and test, Usage.

## 17. As built in Milestone 4

**Services added:** `worker-asr` (image target `asr`, queue `asr`, volume `asrmodels` at `/data/models`, 4 CPUs / 4 GB limit).
The default compose stack now has it; no model is downloaded until someone asks.

**Jobs.** `analyze_source` (validate, proxy, waveform, thumbnail; sets the source status) and `transcribe_source` (extract_audio,
asr_prep, transcribe; never sets the source status). `pipeline/registry.py::stage_names_for_job` picks the stages. A stage
receives `job_params` and `inputs` (the storage keys produced earlier in the same job) so `transcribe` reads the prepared audio
without knowing which earlier stages ran.

**New backend modules:** `ports/asr.py`; `adapters/asr/faster_whisper.py`; `pipeline/asr_options.py`;
`pipeline/stages/{extract_audio,asr_prep,transcribe}.py`; `services/transcript_logic.py` (pure: cache key, edit alignment, cues,
SRT/VTT; unit-tested without a database) and `services/transcripts.py`; `schemas/transcript.py`; `api/v1/transcripts.py`;
`tasks/asr.py` (`asr.download_model`), `tasks/asr_heartbeat.py`, `tasks/asr_hooks.py` (loaded only when `ASR_WORKER=1`);
`db/models/transcript.py`.

**Tables added (migration 0004):** `transcripts, speakers (unused, D-046), transcript_segments, transcript_words`; columns
`video_sources.has_video` and `audio_asset_id`; media asset kinds `audio` and `audio_prep`. Words are rows (queryable by time),
not a JSON blob. No audio in Postgres: only storage keys.

**One transcription, step by step:** `POST /sources/{id}/transcribe` validates (ready, has audio, language, model) -> same source
already has this cache key? answer 200 `reused` -> same file transcribed elsewhere? clone it, 200 `reused` -> no heartbeat? 503 ->
job already running? 409 -> create job and dispatch (202). The worker extracts audio, optionally levels it, ensures the model
exists (downloading with progress), recognises, and `persist_asr` writes version N+1 as current in one transaction. Progress
reaches the browser over the existing WebSocket with `job_kind` so the page can tell the two job kinds apart.

**API:** `POST /sources/{id}/transcribe`; `GET /sources/{id}/transcript` (paged, optional version, optional words);
`GET .../transcript/versions`; `PATCH .../transcript` (edits against a base version); `POST .../transcript/restore`;
`GET .../transcript/export?format=txt|srt|vtt`; `GET /asr/status`; `PUT /asr/settings` (admin); `POST /asr/models/{name}/download`
(admin) and `GET /asr/models/{name}/progress`. `SourceDetail` gained `has_video`, `transcription_job`, `transcript`.

**UI:** a Transcript panel on the source page (start form, live progress, segments synced to the player with click-to-seek,
inline editing, history and restore, TXT/SRT/VTT export, an audio player for audio-only files) and a "Speech recognition" card
in Settings (service status, default model and language, model list with download progress).

## 18. As built in Milestone 5

**Services added:** `worker-llm` (queue `llm`, backend image, `LLM_WORKER=1`).

**Job kind `find_highlights`:** stages `detect_scenes` (media queue; ffmpeg scene score on the editing copy; writes a `scenes`
JSON asset; nothing for audio-only) and `highlights` (llm queue). Like transcription it never touches the source's status.

**New backend modules:** `services/highlight_logic.py` (pure: windows, id parsing, resolution, snapping, duration rules,
padding, scoring, de-duplication; 28 unit tests), `services/highlight_engine.py` (the model calls and the books on what was
dropped and why), `services/highlights.py` (request, store, read, review), `pipeline/stages/{detect_scenes,highlights}.py`,
`api/v1/highlights.py`, `schemas/highlight.py`, `tasks/llm_hooks.py`, `db/models/highlight.py`. Small changes elsewhere:
`ChatRequest.num_ctx` and `LLMService.usable_contexts`, `SourceInfo.proxy_key / waveform_key`, `StageResult.highlights`.

**Tables added (migration 0005):** `highlight_runs`, `highlight_candidates`; `video_sources.scenes_asset_id`; asset kind `scenes`.
A candidate stores no text: only `(start_seg, start_word, end_seg, end_word)` and the padded play range.

**One run, step by step:** `POST /sources/{id}/highlights` validates (ready, has a current transcript, a model is routed) ->
identical run exists? answer 200 `reused` -> no `llm:heartbeat`? 503 -> job running? 409 -> create job (202). The worker finds
scene cuts, reads the transcript, sizes windows to the smallest usable model context, asks per window with schema validation
(<= 2 repairs), resolves ids to words, snaps, scores, drops overlaps, keeps the best N and stores the run in one transaction
with statistics: windows tried and failed, raw count, drops by reason, tokens, estimated cost, models used.

**API:** `POST /sources/{id}/highlights`; `GET /sources/{id}/highlights` and `.../{run_id}` (candidates with their text read
from the transcript); `PATCH /highlights/{candidate_id}` (new / accepted / rejected); `GET|PUT /highlights/settings` (admin).
`SourceDetail` gained `highlights_job` and `highlights` (the latest run).

**UI:** a Highlights panel under the transcript (what to look for, how many, length range, categories; live progress; clips with
their real text, time range, an "AI relevance score" with a breakdown, the model that made them; Preview plays just that clip;
Accept / Reject).


## 19. As built in Milestone 6

Editor, reframing, caption engine, metadata, render, quality checks, download. Decisions: DECISIONS D-058 to D-070.

**Tables** (migration `0006`): `clips` (project, source, optional highlight candidate, `title`, integer `current_version`),
`clip_versions` (immutable: start/end ms, aspect, crop, background, audio, caption template id and style override, captions on/off),
`clip_renders` (version, `kind` preview|final, `render_hash`, state, size, duration, loudness, QC status and report, asset ids),
`clip_metadata` (per clip and platform; `edited` flag, `last_error`), `caption_templates` (built-in and user). Asset kinds added:
`clip_render`, `clip_preview`, `subtitle`, `clip_analysis`. Deviations from §12 are in D-061.

**Pure logic, no I/O** (`app/services/`): `caption_engine.py` (one schema, cues from transcript words, CSS and ASS compilers),
`crop_logic.py`, `render_plan.py` (the ffmpeg argument list), `clip_qc.py` (measurements in, checks out),
`clip_metadata_logic.py` (limits, validation, prompt). Every one has unit tests that need no ffmpeg.

**Pipeline** (media queue; kinds `render_clip`, `render_preview`, `generate_metadata`). Final: `clip_subtitles` (ASS) ->
`clip_loudness` (loudnorm pass 1) -> `clip_render` (one ffmpeg: input-side seek, crop/scale/30 fps/`ass` filter, loudnorm pass 2,
H.264 + AAC, `+faststart`) -> `clip_thumbnail` -> `clip_qc`. Preview: `clip_subtitles` -> `clip_render` (from the proxy, 360x640,
ultrafast) -> `clip_qc`. `clip_qc` hands a `RenderDone` result to the runner hook, which calls `clips.persist_render`. Metadata:
`clip_metadata` on the `llm` queue, one independent model call per platform. A render job carries a full snapshot (D-065).
Audio-only sources render an animated waveform on a solid or blurred background (D-060). A silent source gets a silent track.

**API** (`/api/v1`): `POST /sources/{id}/clips`, `POST /highlights/{id}/clip`, `GET /sources/{id}/clips`,
`GET|DELETE /clips/{id}`, `GET|POST /clips/{id}/versions`, `POST /clips/{id}/render`, `GET /clips/{id}/captions` (SRT/VTT),
`GET|POST /clips/{id}/preview-style`, `GET /clips/{id}/words`, `GET|POST|PUT|DELETE /templates`,
`GET /clips/{id}/metadata`, `PUT /clips/{id}/metadata/{platform}`, `POST /clips/{id}/metadata/generate`. Handlers only validate,
call `services/clips.py` or `services/clip_metadata.py`, and enqueue. The media endpoint serves `clip_render` and `clip_preview`
through signed URLs.

**Frontend**: route `clips/:id` (`features/clips/`): player with caption overlay and crop overlay, timeline (waveform, scene cuts,
trim handles), word list, tabs for shape/captions/sound/text/renders, save-as-version with conflict handling, render list with
stage progress, QC report and download. Source page gets a Clips panel; highlights get "Open in editor"; the dashboard shows clips,
rendered clips and renders that failed their checks.

**Image**: the backend image installs `fontconfig`, `fonts-liberation`, `fonts-dejavu-core` and sets `XDG_CACHE_HOME=/tmp/.cache`
(the app user's home is read-only). Licence question: D-068.

## 20. As built in Milestone 8

Automation engine, guardrails, notifications. Decisions: DECISIONS D-072 to D-081. Publishing (M7) is not built.

**Tables** (migration `0007`): `automation_rules` (project, name, enabled, mode `manual|semi`, `trigger`, `steps`, `config`, `limits`,
`include_existing`, `last_fired_at`, `created_by`), `automation_runs` (rule, project, source, `trigger_kind`, `status`, `step`, `state`
jsonb with done steps / job ids / clip ids / notes, `reason`, decision fields; **unique (rule, source)**), `notifications` (user, kind,
title, body, link, `read_at`, `webhook_status`, `webhook_error`), and `clips.automation_run_id` (set null on delete). Run statuses:
`running, awaiting_approval, approved, rejected, completed, failed, halted, cancelled`. Global switches live in `settings`
(`automation`: pause, spend caps, max active runs; `notify`: the encrypted webhook).

**Code**: `services/automation_logic.py` (pure: validation, candidate selection, limits, spend verdict), `automation.py` (rules, runs,
the engine: `tick`, `advance`, `halt_running`), `automation_settings.py` (pause, caps, spend totals from `ai_usage_logs`),
`notifications.py` (in-app rows, webhook). `tasks/automation.py` holds the two Celery tasks (`automation.tick` every 20 s, `notify.deliver`)
and nothing else. The engine calls the same services as the screens (`transcripts`, `highlights`, `clips`, `clip_metadata`) as the rule's
owner; it adds no processing of its own. Steps: transcribe (skipped when a transcript exists) -> highlights -> clips -> metadata -> render.

**API**: `GET|POST /projects/{id}/automation/rules`, `GET|PUT|DELETE /automation/rules/{id}`, `GET|POST /automation/rules/{id}/runs`,
`GET /automation/runs/{id}`, `POST /automation/runs/{id}/{cancel,retry,approve,reject}`, `GET /automation/status` (everyone),
`GET|PUT /automation/settings`, `POST /automation/pause-all`, `POST /automation/resume`, `PUT /automation/webhook`,
`POST /automation/webhook/test` (admin), `GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all`.

**Frontend**: `projects/:id/automation` (rules, rule form, runs with approve/reject/retry/cancel), a bell with unread count and a paused
banner in the shell (polling every 30 s), and an Automation card in Settings (pause, caps, webhook).

## 21. As built in Milestone 9

MCP server, API tokens, confirmations, audit of tool calls. Decisions: DECISIONS D-082 to D-090. Guide: `docs/MCP.md`.

**Tables** (migration `0008`): `api_tokens` (user, name, SHA-256 hash, prefix, scopes, `expires_at` required, `last_used_at`,
`revoked_at`) and `mcp_confirmations` (user, token, action, target, hash of the code, summary, `expires_at`, `used_at`).

**API side**: `security/api_tokens.py` (pure: token format, scope per HTTP method, the endpoint allow-list), `services/api_tokens.py`
(create / list / revoke, authenticating a request, the per-token rate limit, audit rows, creating and consuming confirmations),
`api/v1/tokens.py` (`GET|POST /tokens`, `DELETE /tokens/{id}`, `POST /confirmations`; session-only). `current_user` now accepts either a
session token or an `ocp_` token; for a token it checks the allow-list, scope and rate limit and marks the request, and the request
middleware writes the audit row after the response. `DELETE /projects/{id}` asks a token for a valid confirmation code.

**MCP package** (`mcp/`, own `pyproject.toml` and lockfile, image `openclipper-mcp`): `config.py`, `client.py` (the only way it talks to
OpenClipper: the REST API with the caller's token; errors become short messages), `models.py` (typed results), `tools.py` (21 tools,
each a thin REST call), `server.py` (stdio: one token from the environment; Streamable HTTP: the caller's own `Authorization` header,
DNS-rebinding protection on), `__main__.py` (`stdio` | `http`). It imports nothing from `backend/app` and has no database access.
Compose service `mcp` (profile `mcp`, published on `127.0.0.1:8765` only).

**Frontend**: `API tokens` page (make, show once with a ready Claude Desktop configuration, list with state and last use, revoke).

## 22. As built in Milestone 10

Retention, backup and restore, hardening, load test, documentation. Decisions: DECISIONS D-091 to D-098. Guide: `docs/ADMIN_GUIDE.md`.

**Tables** (migration `0009`): `retention_policies` (a project's own lifetime for one kind of file; the global policy is in `settings`
under `retention`) and `video_sources.files_removed_at`. `asset_leases` (already present) is now taken at job creation. Soft delete
uses the existing `media_assets.deleted_at`.

**Code**: `services/retention_logic.py` (pure: which asset kinds belong to which policy kind, validating a policy, expiry and trash
timing, quota levels, orphan detection), `services/retention.py` (planning, running with a dry run, trash, restore, orphan sweep,
quota warnings), `api/v1/storage.py` (admin; plus a project owner's `PUT /projects/{id}/retention`), `tasks/retention.py` (hourly:
quota check always, cleanup only if enabled). A `files_removed` guard refuses work that needs a video whose files are gone.
`StorageBackend.stat` now returns the file's modification time so the orphan sweep never touches a file that may be mid-write.

**Operations**: `scripts/backup.sh`, `scripts/restore.sh`, `scripts/restore_test.py`, `scripts/check_secrets.py`,
`scripts/loadtest.py`, `scripts/gen_docs.py`; Makefile targets `backup`, `restore`, `restore-test`. Backup and restore run as the app user
and stream the archive, so they need no root and no capabilities.

**Hardening** (compose): application containers drop all capabilities, forbid privilege escalation, use a read-only root and a small
`/tmp` tmpfs, and have a process cap. nginx: no version, `Permissions-Policy` and `Cross-Origin-Opener-Policy`, access log without
query strings, media streamed unbuffered, and the API address re-resolved per request (an upgrade that replaced only the API used to
leave nginx answering 502). API: `Permissions-Policy`, HSTS when `COOKIE_SECURE`, and a redaction layer on every log record.

**Frontend**: an admin **Storage** page (usage, rules, preview, remove, trash, stray files) and a notice on a video whose files were
removed.

## 23. As built in Milestone 11 (Live)

```
OBS --RTMP :1935--> MediaMTX --RTSP (private network)--> live worker (ffmpeg -c copy, 6 s MPEG-TS pieces, /data/live/<session>/eNNN/)
live link --yt-dlp stdout--pipe--> ffmpeg  (same pieces)                                   |
MediaMTX --HTTP: may this publish/read?--> API  POST /live/auth                            +--> live_segments (Postgres; times only)
                                                                                           +--> every ~30 s of audio --Celery asr--> live_transcript_segments
browser: Live page (create, key shown once) and monitor (status, transcript, cut)
cut --> new VideoSource(kind "live_cut") + ordinary ANALYZE job: live_cut stage -> validate -> proxy -> waveform -> thumbnail
```

**Who may do what.** MediaMTX asks the API for every publish and every read (`authMethod: http`). Publish: only to `live/<session id>`, over RTMP,
with the right `?key=` secret (stored only as a SHA-256 hash, shown once), while the session is waiting, live or reconnecting and not asked to end.
Read: only the user `liveworker` with a password derived from `APP_JWT_SECRET`. Everything else is refused with 403. The endpoint answers only
a caller with no proxy headers, and nginx returns 404 for it. API tokens cannot reach `/live` (not in their allow-list).

**Services.** `mediamtx` and `live-worker` are in the compose profile `live`; both are hardened like the rest. The worker is an asyncio process
(`python -m app.live`), one `SessionRunner` per active session, ticking every 2 s: start or stop the recorder, read ffmpeg's segment index into
`live_segments`, move the state (`waiting` -> `live` -> `reconnecting` -> `ended` / `failed`), prune past the rolling window, feed the transcript.
State is in the database, so a restarted worker picks sessions up again. It writes `live:heartbeat` to Redis (30 s expiry); the API refuses to
create a session without it (`live_unavailable`) and the Live page says so.

**Buffer.** `/data/live/<session>/eNNN/seg-NNNNNN.ts` plus `index.csv`; one folder per stretch (a reconnect starts a new `eNNN`). The timeline is
milliseconds since the session started. Rolling window 120 min; kept 6 h after the end; swept every 10 min together with folders no session owns.
These files are working files, outside storage retention and the asset tables (no binary media in Postgres; only names and times).

**Cut.** `POST /live/{id}/cut` plans the range with `live_logic.plan_cut` (clamps to the buffer, refuses under 1 s or over 30 min, reports gaps),
creates a `live_cut` source and an analyze job. The `live_cut` stage validates every name against `^e\d{3}/seg-\d{6}\.ts$`, concatenates and
re-encodes (x264 veryfast + AAC), so the cut is frame-accurate. The result is a normal video; it cannot be "reprocessed" (the buffer is gone).

**Pure logic** (`services/live_logic.py`, 45 unit tests): keys and secrets, `authorise`, state transitions, segment index parsing, cut planning,
pruning, transcript windows.

**Limits.** `LIVE_MAX_SESSIONS` (default 2) counts sessions only; **CPU, RAM and GPU are not budgeted**. RTMP is unencrypted; the port is bound to
127.0.0.1 unless `RTMP_BIND` says otherwise. The link path is **not verified against YouTube** (tested with a local HLS live stream through the real yt-dlp).
