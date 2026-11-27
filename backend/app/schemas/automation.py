from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field


class RuleIn(BaseModel):
    """Every field is optional on update. Create needs a name; the rest has safe defaults (off, semi, all steps)."""

    name: str | None = Field(default=None, max_length=200)
    enabled: bool | None = None
    mode: str | None = None
    trigger: dict[str, Any] | None = None
    steps: list[str] | None = None
    config: dict[str, Any] | None = None
    limits: dict[str, Any] | None = None
    include_existing: bool | None = None


class StartRunIn(BaseModel):
    source_id: uuid.UUID


class DecisionIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class CapsIn(BaseModel):
    max_spend_day: str | float | None = None
    max_spend_month: str | float | None = None
    max_active_runs: int | None = None


class PauseIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class WebhookIn(BaseModel):
    url: str | None = Field(default=None, max_length=1000)
