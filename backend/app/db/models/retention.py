"""Per-project retention overrides (D-091 to D-094). The global policy lives in `settings` (key `retention`)."""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class RetentionPolicy(IdMixin, TimestampMixin, Base):
    """A project's own lifetime for one kind of file. A kind it does not set follows the global policy."""

    __tablename__ = "retention_policies"
    __table_args__ = (
        UniqueConstraint("project_id", "kind", name="uq_retention_policies_project_kind"),
        CheckConstraint("ttl_days between 1 and 3650", name="ck_retention_policies_ttl"),
        CheckConstraint("kind in ('temp','failed_job','source','clip','thumbnail')", name="ck_retention_policies_kind"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    ttl_days: Mapped[int] = mapped_column(Integer, nullable=False)
