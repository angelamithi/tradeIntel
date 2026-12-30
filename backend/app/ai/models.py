from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, UuidPk

TZ = DateTime(timezone=True)


class PlatformSwitch(Base):
    """Switches that work at once for all tenants. The platform writes them."""

    __tablename__ = "platform_switches"

    name: Mapped[str] = mapped_column(primary_key=True)
    enabled: Mapped[bool]
    reason: Mapped[str] = mapped_column(server_default="", default="")
    changed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    changed_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now(), onupdate=func.now())


class AiSettings(Base):
    """No row means off. A tenant has to turn AI on, after being told what is sent where."""

    __tablename__ = "ai_settings"
    __table_args__ = (CheckConstraint("monthly_token_limit >= 0", name="limit_not_negative"),)

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    enabled: Mapped[bool]
    # Remarks of buyers are free text and may name people in spite of redaction. Off by default.
    share_remarks: Mapped[bool]
    monthly_token_limit: Mapped[int]
    acknowledged_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    acknowledged_at: Mapped[datetime | None] = mapped_column(TZ)
    version: Mapped[int]


class AiUsage(Base):
    __tablename__ = "ai_usage"

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    month: Mapped[date] = mapped_column(primary_key=True)
    tokens: Mapped[int]
    requests: Mapped[int]


class AiRequest(UuidPk, Base):
    __tablename__ = "ai_requests"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="status"),
        Index("ix_ai_requests_user", "tenant_id", "user_id", "created_at"),
        Index(
            "ix_ai_requests_open",
            "status",
            "created_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # Whether the asking session had a verified second factor. Tools that need one check it.
    mfa: Mapped[bool]
    agent: Mapped[str]
    # After redaction. The text as typed is not stored.
    question: Mapped[str]
    status: Mapped[str]
    failure: Mapped[str | None]
    provider: Mapped[str]
    model: Mapped[str]
    prompt_version: Mapped[int]
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Names and outcomes of tool calls, never their content.
    trace: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]", default=list)
    tokens: Mapped[int] = mapped_column(server_default="0", default=0)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(TZ)
    finished_at: Mapped[datetime | None] = mapped_column(TZ)
