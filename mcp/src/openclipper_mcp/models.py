"""What the tools return. Each is a small typed shape, not the API's whole answer: Claude should see what it needs and
nothing it should not (no storage keys, no internal ids it cannot use)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Page[T](_M):
    items: list[T]
    next_cursor: str | None = Field(
        default=None, description="Pass this as `cursor` to get the next page; null = no more."
    )


class Project(_M):
    id: str
    name: str
    description: str | None = None
    my_role: str
    source_count: int = 0
    link: str = ""


class Source(_M):
    id: str
    project_id: str
    title: str
    kind: str
    status: str = Field(
        description="pending, processing, ready or failed. Only a ready video can be transcribed or clipped."
    )
    error_message: str | None = None
    duration_s: float | None = None
    has_audio: bool | None = None
    has_video: bool = True
    link: str = ""
    note: str | None = None


class Stage(_M):
    stage: str
    status: str
    progress: float = 0
    message: str | None = None
    error_message: str | None = None


class Job(_M):
    id: str
    kind: str
    status: str = Field(description="queued, running, succeeded, failed or cancelled.")
    error_message: str | None = None
    stages: list[Stage] = []


class Started(_M):
    """A job was queued, or an identical earlier result was reused (then `job` is null and `message` says so)."""

    reused: bool
    message: str
    job: Job | None = None


class Segment(_M):
    index: int
    start_ms: int
    end_ms: int
    text: str


class Transcript(_M):
    source_id: str
    version: int
    language: str | None = None
    total_segments: int
    returned: int
    next_offset: int | None = Field(
        default=None, description="Pass as `offset` for the next part; null = that was the end."
    )
    segments: list[Segment]


class Highlight(_M):
    id: str
    rank: int
    start_ms: int
    end_ms: int
    title: str
    hook: str | None = None
    text: str | None = None
    score: float = Field(
        description="An AI relevance score from 0 to 100. It is not a prediction of views or engagement."
    )
    status: str


class Highlights(_M):
    source_id: str
    run_id: str | None = None
    candidates: list[Highlight] = []
    message: str = ""


class Render(_M):
    id: str
    kind: str
    version: int
    state: str = Field(description="pending, running, done, failed or cancelled.")
    error: str | None = None
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    loudness_lufs: float | None = None
    qc_status: str | None = Field(
        default=None, description="pass, warn or fail: automatic quality checks, not a judgement of quality."
    )
    qc_problems: list[str] = []
    download_url: str | None = Field(default=None, description="A temporary link to the finished MP4.")


class Clip(_M):
    id: str
    source_id: str
    title: str
    version: int
    start_ms: int
    end_ms: int
    aspect: str
    captions: dict[str, Any] = {}
    renders: list[Render] = []
    link: str = ""


class ClipSummary(_M):
    id: str
    title: str
    version: int
    start_ms: int
    end_ms: int
    aspect: str
    best_render_state: str | None = None


class Captions(_M):
    clip_id: str
    version: int
    template: str | None = None
    srt: str = Field(description="The captions as SRT text, so you can read what will be burned in.")


class MetadataText(_M):
    platform: str
    title: str | None = None
    description: str | None = None
    hashtags: list[str] = []
    edited_by_a_person: bool = False
    problems: list[str] = []
    warnings: list[str] = []


class Metadata(_M):
    clip_id: str
    platforms: list[MetadataText]


class Confirmation(_M):
    """Nothing has happened yet. Show `summary` to the person; only if they agree, call the tool again with `confirmation_token`."""

    done: bool = False
    summary: str
    confirmation_token: str
    expires_at: str
    next_step: str


class Deleted(_M):
    done: bool = True
    message: str


class ModelUsage(_M):
    provider: str
    model: str
    calls: int
    errors: int
    tokens_in: int
    tokens_out: int
    cost_est: str | None = None
    calls_with_unknown_cost: int = 0


class UsageReport(_M):
    days: int
    calls: int
    errors: int
    tokens_in: int
    tokens_out: int
    cost_est_usd: str | None = Field(default=None, description="Estimated, from known prices only.")
    calls_with_unknown_cost: int = Field(
        default=0, description="Calls whose price is unknown. They are not counted as $0."
    )
    by_model: list[ModelUsage] = []


class StorageReport(_M):
    storage_bytes: int
    projects: int
    sources: int
    clips: int
    clips_rendered: int
    note: str = "Total bytes of stored media this account can see."
