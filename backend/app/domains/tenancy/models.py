from datetime import datetime
from uuid import UUID

from sqlalchemy import CHAR, CheckConstraint, DateTime, ForeignKey, Index, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk

USABLE_STATUSES = ("trial", "active")


class Tenant(UuidPk, Timestamps, Base):
    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint("status IN ('trial', 'active', 'suspended', 'closed')", name="status"),
        CheckConstraint("slug ~ '^[a-z0-9]([a-z0-9-]{1,48}[a-z0-9])$'", name="slug_format"),
        CheckConstraint("base_currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("stock_costing IN ('fifo', 'weighted_average')", name="stock_costing"),
        CheckConstraint("country_code ~ '^[A-Z]{2}$'", name="country_format"),
        Index("ix_tenants_page", "created_at", "id"),
    )

    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    contact_email: Mapped[str]
    status: Mapped[str]
    status_reason: Mapped[str | None]
    country_code: Mapped[str] = mapped_column(CHAR(2), server_default="KE")
    base_currency: Mapped[str] = mapped_column(CHAR(3), server_default="KES")
    timezone: Mapped[str] = mapped_column(server_default="Africa/Nairobi")
    stock_costing: Mapped[str] = mapped_column(server_default="fifo")
    # Incremented in the same transaction as any change to roles or memberships (ADR-0006).
    authz_version: Mapped[int] = mapped_column(server_default="1")
    version: Mapped[int] = mapped_column(server_default="1")


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint("seat_limit > 0", name="seat_limit_positive"),
        CheckConstraint("photo_quota_mb >= 0", name="photo_quota_not_negative"),
        CheckConstraint("ai_monthly_tokens >= 0", name="ai_quota_not_negative"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    plan_code: Mapped[str] = mapped_column(ForeignKey("plans.code"))
    # Copied from the plan when it was given, and adjustable for one organisation.
    seat_limit: Mapped[int]
    ai_monthly_tokens: Mapped[int] = mapped_column(server_default="500000", default=500_000)
    modules_off: Mapped[list[str]] = mapped_column(JSONB, server_default="[]", default=list)
    photo_quota_mb: Mapped[int] = mapped_column(server_default="2048", default=2048)
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(server_default="1", default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class UsageCounter(Base):
    """Aggregates the platform may see without access to the underlying rows."""

    __tablename__ = "usage_counters"

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    metric: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[int]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Branch(UuidPk, Timestamps, Base):
    __tablename__ = "branches"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "code"),
        Index("ix_branches_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    code: Mapped[str]
    name: Mapped[str]
    town: Mapped[str | None]
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)
    version: Mapped[int] = mapped_column(server_default="1", default=1)
