from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk

TZ = DateTime(timezone=True)
KINDS = ("access", "copy", "correction", "erasure", "objection")
BASES = (
    "consent", "contract", "legal_obligation", "vital_interests", "public_interest", "legitimate_interests",
)  # fmt: skip


class RetentionPolicy(Base):
    """A row exists only when a tenant changed the defaults. The limits are in privacy/service.py."""

    __tablename__ = "retention_policies"
    __table_args__ = (
        CheckConstraint(
            "contact_months > 0 AND location_days > 0 AND photo_months > 0 AND rejected_photo_days > 0",
            name="positive",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    contact_months: Mapped[int]
    location_days: Mapped[int]
    photo_months: Mapped[int]
    rejected_photo_days: Mapped[int]
    version: Mapped[int] = mapped_column(server_default="1", default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PrivacyRequest(UuidPk, Base):
    """Somebody asks what is kept about them, or wants it corrected or gone."""

    __tablename__ = "privacy_requests"
    __table_args__ = (
        CheckConstraint("kind IN ('" + "', '".join(KINDS) + "')", name="kind"),
        CheckConstraint("status IN ('open', 'done', 'refused')", name="status"),
        CheckConstraint("(status = 'open') = (closed_at IS NULL)", name="closed"),
        # Data about a person goes only to that person.
        CheckConstraint("status <> 'done' OR identity_note <> ''", name="identity"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "customer_id"], ["customers.tenant_id", "customers.id"]),
        Index("ix_privacy_requests_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    kind: Mapped[str]
    person: Mapped[str | None]  # Emptied by the retention job some time after the request was closed
    contact: Mapped[str | None]
    details: Mapped[str | None]
    customer_id: Mapped[UUID | None]
    received_on: Mapped[date]
    due_on: Mapped[date]
    status: Mapped[str] = mapped_column(server_default="open", default="open")
    identity_note: Mapped[str] = mapped_column(server_default="", default="")  # How it was checked who asks
    outcome: Mapped[str | None]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    closed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(TZ)


class PrivacyNotice(UuidPk, Base):
    """What people are told before their details are written down. Each change is a new version."""

    __tablename__ = "privacy_notices"
    __table_args__ = (
        CheckConstraint("language IN ('en', 'sw')", name="language"),
        UniqueConstraint("tenant_id", "language", "version"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    language: Mapped[str]
    version: Mapped[int]
    text: Mapped[str]
    published_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class ProcessingActivity(UuidPk, Timestamps, Base):
    """The organisation's own record of what it does with personal data and on what basis."""

    __tablename__ = "processing_activities"
    __table_args__ = (
        CheckConstraint("basis IN ('" + "', '".join(BASES) + "')", name="basis"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "name"),
        Index("ix_processing_activities_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str]
    purpose: Mapped[str]
    basis: Mapped[str]
    people: Mapped[str]
    data: Mapped[str]
    recipients: Mapped[str] = mapped_column(server_default="", default="")
    kept_for: Mapped[str]
    abroad: Mapped[str] = mapped_column(server_default="", default="")  # Where to and on what safeguard
    reviewed_on: Mapped[date | None]
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)
    version: Mapped[int] = mapped_column(server_default="1", default=1)
