"""Live sessions, their buffered segments and their live transcript (D-100 to D-106)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class LiveSession(IdMixin, TimestampMixin, Base):
    __tablename__ = "live_sessions"
    __table_args__ = (
        CheckConstraint("kind in ('rtmp', 'link')", name="ck_live_sessions_kind"),
        CheckConstraint("status in ('waiting','live','reconnecting','ended','failed')", name="ck_live_sessions_status"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    origin_url: Mapped[str | None] = mapped_column(Text)  # link sessions only
    secret_hash: Mapped[str | None] = mapped_column(String(64))  # rtmp sessions only; the secret itself is shown once
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="waiting")
    error: Mapped[str | None] = mapped_column(Text)
    end_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    reconnect_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    epoch: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")  # a new one after each reconnect
    timeline_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")  # newest recorded moment
    transcript_until_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    transcript_note: Mapped[str | None] = mapped_column(Text)  # why the live transcript is off, if it is
    window_minutes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="120")


class LiveSegment(IdMixin, Base):
    __tablename__ = "live_segments"
    __table_args__ = (UniqueConstraint("session_id", "name", name="uq_live_segments_session_name"),)

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("live_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(60), nullable=False)  # "e000/seg-000012.ts"
    start_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LiveTranscriptSegment(IdMixin, Base):
    __tablename__ = "live_transcript_segments"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("live_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    start_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
