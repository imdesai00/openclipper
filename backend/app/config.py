"""Application settings. The app refuses to start when required secrets are missing."""

from __future__ import annotations

import base64
import binascii
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    env: Literal["development", "production", "test"] = Field("production", alias="APP_ENV")
    database_url: str = Field(alias="DATABASE_URL")
    redis_url: str = Field(alias="REDIS_URL")

    # Master key for envelope encryption of credentials (used from Milestone 3 on).
    # 32 random bytes, base64 encoded (see .env.example for the generator command).
    encryption_key: SecretStr = Field(alias="APP_ENCRYPTION_KEY")
    # Old master key(s), comma separated base64, kept only while rotating: `python -m app.cli rotate-encryption-key`.
    encryption_key_previous: SecretStr | None = Field(None, alias="APP_ENCRYPTION_KEY_PREVIOUS")
    jwt_secret: SecretStr = Field(alias="APP_JWT_SECRET")

    access_token_ttl_seconds: int = Field(900, alias="ACCESS_TOKEN_TTL_SECONDS", ge=60)
    refresh_token_ttl_seconds: int = Field(60 * 60 * 24 * 14, alias="REFRESH_TOKEN_TTL_SECONDS")
    invite_ttl_seconds: int = Field(60 * 60 * 24 * 7, alias="INVITE_TTL_SECONDS")
    cookie_secure: bool = Field(True, alias="COOKIE_SECURE")

    cors_origins: list[str] = Field(default_factory=list, alias="CORS_ORIGINS")
    enable_api_docs: bool = Field(False, alias="ENABLE_API_DOCS")

    # Live sessions (D-100 to D-106)
    live_dir: str = Field("/data/live", alias="LIVE_DIR")
    live_max_sessions: int = Field(2, alias="LIVE_MAX_SESSIONS", ge=0, le=20)
    live_window_minutes: int = Field(120, alias="LIVE_WINDOW_MINUTES", ge=5, le=1440)
    live_keep_after_end_hours: int = Field(6, alias="LIVE_KEEP_AFTER_END_HOURS", ge=0, le=168)
    live_reconnect_grace_seconds: int = Field(60, alias="LIVE_RECONNECT_GRACE_SECONDS", ge=5, le=3600)
    live_asr_model: str = Field("tiny", alias="LIVE_ASR_MODEL")  # small and fast: it must keep up with real time
    mediamtx_api_url: str = Field("http://mediamtx:9997", alias="MEDIAMTX_API_URL")
    mediamtx_rtsp_url: str = Field("rtsp://mediamtx:8554", alias="MEDIAMTX_RTSP_URL")
    rtmp_public_host: str = Field("localhost:1935", alias="RTMP_PUBLIC_HOST")
    api_token_rate_limit_per_minute: int = Field(120, alias="API_TOKEN_RATE_LIMIT_PER_MINUTE")
    login_rate_limit_per_ip: int = Field(20, alias="LOGIN_RATE_LIMIT_PER_IP")
    login_rate_limit_per_email: int = Field(8, alias="LOGIN_RATE_LIMIT_PER_EMAIL")
    login_rate_window_seconds: int = Field(300, alias="LOGIN_RATE_WINDOW_SECONDS")
    api_rate_limit_per_minute: int = Field(600, alias="API_RATE_LIMIT_PER_MINUTE")

    log_level: str = Field("INFO", alias="LOG_LEVEL")

    # --- Storage ---
    storage_backend: Literal["local", "s3"] = Field("local", alias="STORAGE_BACKEND")
    storage_local_root: str = Field("/data/storage", alias="STORAGE_LOCAL_ROOT")
    upload_staging_dir: str = Field("/data/staging", alias="UPLOAD_STAGING_DIR")
    scratch_dir: str = Field("/data/scratch", alias="SCRATCH_DIR")
    s3_endpoint_url: str | None = Field(None, alias="S3_ENDPOINT_URL")
    s3_bucket: str | None = Field(None, alias="S3_BUCKET")
    s3_region: str = Field("us-east-1", alias="S3_REGION")
    s3_access_key: SecretStr | None = Field(None, alias="S3_ACCESS_KEY")
    s3_secret_key: SecretStr | None = Field(None, alias="S3_SECRET_KEY")

    # --- Uploads / media safety ---
    max_upload_bytes: int = Field(20 * 1024**3, alias="MAX_UPLOAD_BYTES", ge=1)
    upload_max_chunk_bytes: int = Field(512 * 1024**2, alias="UPLOAD_MAX_CHUNK_BYTES", ge=1)
    upload_ttl_seconds: int = Field(60 * 60 * 24, alias="UPLOAD_TTL_SECONDS", ge=60)
    media_url_ttl_seconds: int = Field(600, alias="MEDIA_URL_TTL_SECONDS", ge=30)
    ffmpeg_timeout_seconds: int = Field(6 * 3600, alias="FFMPEG_TIMEOUT_SECONDS", ge=10)
    ffmpeg_threads: int = Field(0, alias="FFMPEG_THREADS", ge=0)  # 0 = ffmpeg decides
    proxy_height: int = Field(720, alias="PROXY_HEIGHT", ge=144, le=2160)
    proxy_crf: int = Field(23, alias="PROXY_CRF", ge=0, le=51)
    proxy_preset: str = Field("veryfast", alias="PROXY_PRESET")

    # --- AI providers ---
    ollama_base_url: str = Field("http://ollama:11434", alias="OLLAMA_BASE_URL")  # preset shown in the UI
    llm_max_attempts: int = Field(3, alias="LLM_MAX_ATTEMPTS", ge=1, le=6)
    llm_backoff_base_seconds: float = Field(0.5, alias="LLM_BACKOFF_BASE_SECONDS", ge=0)
    llm_breaker_threshold: int = Field(5, alias="LLM_BREAKER_THRESHOLD", ge=1)
    llm_breaker_cooldown_seconds: int = Field(30, alias="LLM_BREAKER_COOLDOWN_SECONDS", ge=1)

    # --- Speech recognition (faster-whisper) ---
    whisper_model: str = Field("small", alias="WHISPER_MODEL")  # default for new jobs; admins can change it in the app
    whisper_device: Literal["auto", "cpu", "cuda"] = Field("auto", alias="WHISPER_DEVICE")
    whisper_compute_type: str = Field("auto", alias="WHISPER_COMPUTE_TYPE")  # auto: int8 on CPU, float16 on GPU
    whisper_cache_dir: str = Field("/data/models", alias="WHISPER_CACHE_DIR")
    whisper_cpu_threads: int = Field(0, alias="WHISPER_CPU_THREADS", ge=0)  # 0 = library default
    asr_vad: bool = Field(True, alias="ASR_VAD")  # skip silence before recognition (fewer hallucinated words)
    asr_loudnorm: bool = Field(True, alias="ASR_LOUDNORM")  # level the audio for recognition only, never for output
    asr_denoise: bool = Field(False, alias="ASR_DENOISE")
    # Scene detection: ffmpeg's scene score (0 to 1) above which a frame counts as a cut. Lower finds more cuts.
    scene_threshold: float = Field(0.3, alias="SCENE_THRESHOLD", gt=0, lt=1)

    # --- Link ingestion (optional add-on, see DECISIONS D-010) ---
    ytdlp_max_height: int = Field(1080, alias="YTDLP_MAX_HEIGHT", ge=144)
    ytdlp_timeout_seconds: int = Field(4 * 3600, alias="YTDLP_TIMEOUT_SECONDS", ge=30)
    direct_url_max_bytes: int = Field(5 * 1024**3, alias="DIRECT_URL_MAX_BYTES", ge=1)
    direct_url_timeout_seconds: int = Field(3600, alias="DIRECT_URL_TIMEOUT_SECONDS", ge=5)
    # Home-lab option: allow fetching from private-network hosts (e.g. a NAS). Off by default (SSRF).
    direct_url_allow_private: bool = Field(False, alias="DIRECT_URL_ALLOW_PRIVATE")

    @field_validator("encryption_key")
    @classmethod
    def _check_encryption_key(cls, v: SecretStr) -> SecretStr:
        try:
            raw = base64.b64decode(v.get_secret_value(), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("APP_ENCRYPTION_KEY must be base64") from exc
        if len(raw) != 32:
            raise ValueError("APP_ENCRYPTION_KEY must decode to exactly 32 bytes")
        return v

    @field_validator("encryption_key_previous")
    @classmethod
    def _check_previous_keys(cls, v: SecretStr | None) -> SecretStr | None:
        if v is None:
            return v
        for part in filter(None, (p.strip() for p in v.get_secret_value().split(","))):
            try:
                if len(base64.b64decode(part, validate=True)) != 32:
                    raise ValueError
            except (binascii.Error, ValueError) as exc:
                raise ValueError("APP_ENCRYPTION_KEY_PREVIOUS must be comma separated base64 of 32 bytes") from exc
        return v

    @field_validator("jwt_secret")
    @classmethod
    def _check_jwt_secret(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:
            raise ValueError("APP_JWT_SECRET must be at least 32 characters")
        return v

    @field_validator("database_url")
    @classmethod
    def _check_db_url(cls, v: str) -> str:
        if not v.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use the postgresql+asyncpg:// scheme")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
