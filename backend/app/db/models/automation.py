"""Automation rules, their runs, and in-app notifications (SPEC §6.L, DECISIONS D-072 to D-076)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin

RULE_MODES = ("manual", "semi")  # "auto" is not offered until publishing exists (D-073)
RUN_STATUSES = ("running", "awaiting_approval", "approved", "rejected", "completed", "failed", "halted", "cancelled")
TRIGGER_KINDS = ("source_ready", "schedule", "manual")


class AutomationRule(IdMixin, TimestampMixin, Base):
    __tablename__ = "automation_rules"
    __table_args__ = (CheckConstraint("mode in ('manual', 'semi')", name="ck_automation_rules_mode"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    trigger: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    steps: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    limits: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    include_existing: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The run acts as this person: their role in the project decides what it may do.
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)


class AutomationRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "automation_runs"
    __table_args__ = (
        # Duplicate prevention: one rule never processes the same source twice (retry reuses the row).
        UniqueConstraint("rule_id", "source_id", name="uq_automation_runs_rule_source"),
        CheckConstraint(
            "status in ('running','awaiting_approval','approved','rejected','completed','failed','halted','cancelled')",
            name="ck_automation_runs_status",
        ),
    )

    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("video_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trigger_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="running")
    step: Mapped[str | None] = mapped_column(String(30))
    state: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    reason: Mapped[str | None] = mapped_column(Text)  # why it failed or was halted, in words a person can act on
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)


class Notification(IdMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_unread", "user_id", "read_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    link: Mapped[str | None] = mapped_column(String(300))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Webhook delivery is per event, not per reader: only the first notification of an event carries it.
    webhook_status: Mapped[str | None] = mapped_column(String(10))  # sent | failed
    webhook_error: Mapped[str | None] = mapped_column(Text)
