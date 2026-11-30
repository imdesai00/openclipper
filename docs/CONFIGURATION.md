# Configuration reference

Generated from `backend/app/config.py` by `scripts/gen_docs.py`: do not edit by hand. Set these in `.env` (copy
`.env.example`; `make env` generates the secrets). A variable not set keeps its default.

| Variable | Type | Default | Notes |
|---|---|---|---|
| `ACCESS_TOKEN_TTL_SECONDS` | number | `900` | How long a sign-in token lasts before it is renewed silently. Short on purpose. |
| `API_RATE_LIMIT_PER_MINUTE` | number | `600` | Requests per minute per IP address across the whole API. Over it the answer is HTTP 429. |
| `API_TOKEN_RATE_LIMIT_PER_MINUTE` | number | `120` | Requests per minute for each API token (what Claude / the MCP server uses). |
| `APP_ENCRYPTION_KEY` | secret | **required** | 32 random bytes, base64. Encrypts stored AI provider keys and the webhook address. If you lose it, those cannot be read again. `make env` makes it. |
| `APP_ENCRYPTION_KEY_PREVIOUS` | secret | (none) | Comma-separated older keys, for rotating: new data uses the current key, old data still opens. |
| `APP_ENV` | Literal['development', 'production', 'test'] | `production` | development, production or test. Leave as production. |
| `APP_JWT_SECRET` | secret | **required** | Signs sign-in tokens and media links. 48 or more random characters. |
| `ASR_DENOISE` | bool | `False` | Reduce background noise before speech recognition (slower). |
| `ASR_LOUDNORM` | bool | `True` | Even out the volume of the audio before speech recognition. |
| `ASR_VAD` | bool | `True` | Skip silence before speech recognition (voice activity detection). |
| `COOKIE_SECURE` | bool | `True` | true when OpenClipper is served over HTTPS (also turns on the HSTS header). false for plain http://localhost or a LAN address. |
| `CORS_ORIGINS` | list[str] | (computed) | Websites allowed to call the API from a browser, comma separated. Leave empty: the app is served from the same address. |
| `DATABASE_URL` | str | **required** | PostgreSQL connection string. Compose builds it from the POSTGRES_* values. |
| `DIRECT_URL_ALLOW_PRIVATE` | bool | `False` | Let link downloads and the notification webhook reach private network addresses. Off blocks them (protection against server-side request forgery). Turn on only if you need it, e.g. a private ntfy server. |
| `DIRECT_URL_MAX_BYTES` | number | `5368709120` | Largest file a direct link download may fetch. |
| `DIRECT_URL_TIMEOUT_SECONDS` | number | `3600` | Longest a direct link download may take. |
| `ENABLE_API_DOCS` | bool | `False` | Serve the interactive API pages at /api/docs. Keep false on anything reachable from the internet. |
| `FFMPEG_THREADS` | number | `0` | Threads per ffmpeg process. 0 lets ffmpeg decide. |
| `FFMPEG_TIMEOUT_SECONDS` | number | `21600` | Longest any single ffmpeg run may take before it is stopped. |
| `INVITE_TTL_SECONDS` | number | `604800` | How long an invitation link works. |
| `LIVE_ASR_MODEL` | str | `tiny` |  |
| `LIVE_DIR` | str | `/data/live` |  |
| `LIVE_KEEP_AFTER_END_HOURS` | number | `6` |  |
| `LIVE_MAX_SESSIONS` | number | `2` |  |
| `LIVE_RECONNECT_GRACE_SECONDS` | number | `60` |  |
| `LIVE_WINDOW_MINUTES` | number | `120` |  |
| `LLM_BACKOFF_BASE_SECONDS` | number | `0.5` | First wait before retrying a failed AI model call; it grows with each retry. |
| `LLM_BREAKER_COOLDOWN_SECONDS` | number | `30` | After repeated failures a model is skipped for this long. |
| `LLM_BREAKER_THRESHOLD` | number | `5` | How many failures in a row put a model in that cool-down. |
| `LLM_MAX_ATTEMPTS` | number | `3` | Attempts per AI model call (1 to 6). |
| `LOGIN_RATE_LIMIT_PER_EMAIL` | number | `8` | Sign-in attempts per account within the window. Over it: HTTP 429. |
| `LOGIN_RATE_LIMIT_PER_IP` | number | `20` | Sign-in attempts per IP address within the window. |
| `LOGIN_RATE_WINDOW_SECONDS` | number | `300` | The window those two limits count in. |
| `LOG_LEVEL` | str | `INFO` | DEBUG, INFO, WARNING or ERROR. |
| `MAX_UPLOAD_BYTES` | number | `21474836480` | Largest file a person may upload (default 20 GiB). |
| `MEDIAMTX_API_URL` | str | `http://mediamtx:9997` |  |
| `MEDIAMTX_RTSP_URL` | str | `rtsp://mediamtx:8554` |  |
| `MEDIA_URL_TTL_SECONDS` | number | `600` | How long a signed link to a video or image works. |
| `OLLAMA_BASE_URL` | str | `http://ollama:11434` | Where the included Ollama is. Change only to use an Ollama running elsewhere. |
| `PROXY_CRF` | number | `23` | Quality of the browser-playable copy (lower is better and bigger). |
| `PROXY_HEIGHT` | number | `720` | Height in pixels of the browser-playable copy used for editing. |
| `PROXY_PRESET` | str | `veryfast` | ffmpeg speed/size trade-off for that copy. |
| `REDIS_URL` | str | **required** | Queue and cache (Valkey). Compose sets it. |
| `REFRESH_TOKEN_TTL_SECONDS` | number | `1209600` | How long someone stays signed in without using the app. |
| `RTMP_PUBLIC_HOST` | str | `localhost:1935` |  |
| `S3_ACCESS_KEY` | secret | (none) | For STORAGE_BACKEND=s3 only. |
| `S3_BUCKET` | text | (none) | For STORAGE_BACKEND=s3 only. |
| `S3_ENDPOINT_URL` | text | (none) | For STORAGE_BACKEND=s3 only (any S3-compatible server). |
| `S3_REGION` | str | `us-east-1` | For STORAGE_BACKEND=s3 only. |
| `S3_SECRET_KEY` | secret | (none) | For STORAGE_BACKEND=s3 only. |
| `SCENE_THRESHOLD` | number | `0.3` | Sensitivity of scene-cut detection, 0 to 1. Lower finds more cuts. |
| `SCRATCH_DIR` | str | `/data/scratch` | Working space for processing. Not backed up. |
| `STORAGE_BACKEND` | Literal['local', 's3'] | `local` | local (a folder in the data volume) or s3. |
| `STORAGE_LOCAL_ROOT` | str | `/data/storage` | Where media files are kept when STORAGE_BACKEND=local. This is what a backup copies. |
| `UPLOAD_MAX_CHUNK_BYTES` | number | `536870912` | Largest single piece of an upload. Must not exceed the web server's body limit. |
| `UPLOAD_STAGING_DIR` | str | `/data/staging` | Where unfinished uploads wait. |
| `UPLOAD_TTL_SECONDS` | number | `86400` | How long an unfinished upload may wait before it is thrown away. |
| `WHISPER_CACHE_DIR` | str | `/data/models` | Where downloaded speech models are kept. |
| `WHISPER_COMPUTE_TYPE` | str | `auto` | Numeric precision for speech recognition. auto picks one for your hardware. |
| `WHISPER_CPU_THREADS` | number | `0` | CPU threads for speech recognition. 0 lets the library decide. |
| `WHISPER_DEVICE` | Literal['auto', 'cpu', 'cuda'] | `auto` | auto, cpu or cuda. A GPU is never required. |
| `WHISPER_MODEL` | str | `small` | Default speech model (tiny, base, small, ...). Bigger is more accurate and slower. |
| `YTDLP_MAX_HEIGHT` | number | `1080` | Largest video height a YouTube link download fetches. |
| `YTDLP_TIMEOUT_SECONDS` | number | `14400` | Longest a YouTube link download may take. |

Secrets (`APP_ENCRYPTION_KEY`, `APP_JWT_SECRET`, `POSTGRES_PASSWORD`) must be long and random; `make env` makes them.
The app refuses to start without `APP_ENCRYPTION_KEY`.
