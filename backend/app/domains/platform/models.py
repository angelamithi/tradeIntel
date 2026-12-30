from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk

TZ = DateTime(timezone=True)


class PlatformAdmin(Base):
    """Written only by the CLI through the migration role. No runtime role may insert here."""

    __tablename__ = "platform_admins"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    granted_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class Plan(Timestamps, Base):
    """What an organisation gets when the plan is given to it. A later change of the plan does not reach back."""

    __tablename__ = "plans"
    __table_args__ = (
        CheckConstraint("code ~ '^[a-z][a-z0-9_-]{1,30}$'", name="code"),
        CheckConstraint("seat_limit > 0 AND storage_mb >= 0 AND ai_monthly_tokens >= 0", name="limits"),
        CheckConstraint("(monthly_price IS NULL) = (currency IS NULL)", name="price"),
        CheckConstraint("monthly_price >= 0", name="price_not_negative"),
    )

    code: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    seat_limit: Mapped[int]
    storage_mb: Mapped[int]
    ai_monthly_tokens: Mapped[int]
    modules_off: Mapped[list[str]] = mapped_column(JSONB, server_default="[]", default=list)
    monthly_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))  # Null: agreed with each customer
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)
    version: Mapped[int] = mapped_column(server_default="1", default=1)


class Charge(UuidPk, Base):
    """What an organisation owes for TradeIntel. Entered and marked as paid by hand: no money is collected here."""

    __tablename__ = "charges"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'paid', 'cancelled')", name="status"),
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint("period_to >= period_from", name="period"),
        CheckConstraint("(status = 'paid') = (paid_on IS NOT NULL)", name="paid"),
        UniqueConstraint("tenant_id", "id"),
        Index("ix_charges_page", "tenant_id", "created_at", "id"),
        # One charge per period, unless the first was cancelled.
        Index(
            "uq_charges_period",
            "tenant_id",
            "period_from",
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str] = mapped_column(unique=True)
    description: Mapped[str]
    period_from: Mapped[date]
    period_to: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(CHAR(3))
    due_on: Mapped[date]
    status: Mapped[str] = mapped_column(server_default="open", default="open")
    paid_on: Mapped[date | None]
    reference: Mapped[str] = mapped_column(server_default="", default="")
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class Announcement(UuidPk, Base):
    """Shown to everyone who is signed in, for example during a disturbance."""

    __tablename__ = "announcements"
    __table_args__ = (
        CheckConstraint("severity IN ('info', 'warning', 'incident')", name="severity"),
        CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="period"),
        Index("ix_announcements_page", "created_at", "id"),
    )

    severity: Mapped[str]
    message: Mapped[str]
    starts_at: Mapped[datetime] = mapped_column(TZ)
    ends_at: Mapped[datetime | None] = mapped_column(TZ)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class SystemCheck(Base):
    """When something last worked: the worker, the scheduler, each kind of backup, a restore."""

    __tablename__ = "system_checks"

    name: Mapped[str] = mapped_column(primary_key=True)
    ok_at: Mapped[datetime] = mapped_column(TZ)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}", default=dict)


class SupportAccess(UuidPk, Base):
    """A platform administrator asks, an owner or administrator of the organisation decides. Reading only."""

    __tablename__ = "support_access"
    __table_args__ = (
        CheckConstraint("status IN ('requested', 'approved', 'refused', 'ended')", name="status"),
        CheckConstraint("hours BETWEEN 1 AND 72", name="hours"),
        CheckConstraint("status <> 'approved' OR (decided_by IS NOT NULL AND expires_at IS NOT NULL)", name="approved"),
        # Nobody lets themselves in.
        CheckConstraint("decided_by IS NULL OR decided_by <> user_id OR status <> 'approved'", name="other_person"),
        UniqueConstraint("tenant_id", "id"),
        Index("ix_support_access_page", "tenant_id", "created_at", "id"),
        Index("ix_support_access_user", "user_id", postgresql_where=text("status = 'approved'")),
        Index(
            "uq_support_access_open", "tenant_id", "user_id", unique=True,
            postgresql_where=text("status IN ('requested', 'approved')"),
        ),
    )  # fmt: skip

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    user_name: Mapped[str]  # The organisation cannot look up people who are not its members
    reason: Mapped[str]
    areas: Mapped[list[str]] = mapped_column(JSONB)
    hours: Mapped[int]
    status: Mapped[str] = mapped_column(server_default="requested", default="requested")
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    expires_at: Mapped[datetime | None] = mapped_column(TZ)
    ended_at: Mapped[datetime | None] = mapped_column(TZ)
