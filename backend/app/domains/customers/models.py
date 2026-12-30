from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk

TZ = DateTime(timezone=True)
BUSINESS_TYPES = (
    "retailer", "wholesaler", "supermarket", "hardware_store", "workshop", "contractor", "institution",
    "distributor", "other",
)  # fmt: skip


class Customer(UuidPk, Timestamps, Base):
    """A business that buys or may buy. Personal data about its people is kept in Contact only."""

    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint("status IN ('prospect', 'active', 'archived')", name="status"),
        CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="location_pair"),
        CheckConstraint(
            "latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180", name="location_range"
        ),
        # A location is stored only when the business agreed to it.
        CheckConstraint("latitude IS NULL OR location_agreed_at IS NOT NULL", name="location_agreed"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "branch_id"], ["branches.tenant_id", "branches.id"]),
        ForeignKeyConstraint(["tenant_id", "created_by"], ["memberships.tenant_id", "memberships.id"]),
        ForeignKeyConstraint(["tenant_id", "merged_into_id"], ["customers.tenant_id", "customers.id"]),
        CheckConstraint("merged_into_id IS NULL OR status = 'archived'", name="merged"),
        Index("ix_customers_page", "tenant_id", "created_at", "id"),
        Index("ix_customers_town", "tenant_id", text("lower(town)")),
        Index(
            "ix_customers_name_trgm", "name", postgresql_using="gin", postgresql_ops={"name": "gin_trgm_ops"}
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    branch_id: Mapped[UUID | None]
    created_by: Mapped[UUID]
    name: Mapped[str]
    business_type: Mapped[str]
    town: Mapped[str]
    area: Mapped[str] = mapped_column(server_default="", default="")
    landmark: Mapped[str] = mapped_column(server_default="", default="")
    status: Mapped[str] = mapped_column(server_default="prospect", default="prospect")
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(8, 5))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(8, 5))
    location_agreed_at: Mapped[datetime | None] = mapped_column(TZ)
    location_coarsened_at: Mapped[datetime | None] = mapped_column(TZ)
    merged_into_id: Mapped[UUID | None]  # Recorded twice. Everything moved to that customer
    last_activity_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    version: Mapped[int] = mapped_column(server_default="1", default=1)


class Contact(UuidPk, Timestamps, Base):
    """The minimum needed to follow up: a name or role and a phone number. No email, ID number or birth date."""

    __tablename__ = "contacts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"], ["customers.tenant_id", "customers.id"], ondelete="CASCADE"
        ),
        Index("ix_contacts_customer", "tenant_id", "customer_id"),
        Index("ix_contacts_phone", "tenant_id", "phone"),
    )

    tenant_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    name: Mapped[str | None]
    job_role: Mapped[str | None]
    phone: Mapped[str | None]
    # When the person was told who collects this and why. Required to store personal data.
    notice_given_at: Mapped[datetime] = mapped_column(TZ)


class Assignment(UuidPk, Timestamps, Base):
    """Gives a marketer one customer, or every customer in a town."""

    __tablename__ = "assignments"
    __table_args__ = (
        CheckConstraint("num_nonnulls(customer_id, town) = 1", name="one_target"),
        ForeignKeyConstraint(["tenant_id", "membership_id"], ["memberships.tenant_id", "memberships.id"]),
        ForeignKeyConstraint(["tenant_id", "customer_id"], ["customers.tenant_id", "customers.id"]),
        Index(
            "uq_assignments_active",
            "tenant_id", "membership_id", "customer_id", text("lower(town)"),
            unique=True, postgresql_where=text("ended_at IS NULL"), postgresql_nulls_not_distinct=True,
        ),
        Index("ix_assignments_page", "tenant_id", "created_at", "id"),
    )  # fmt: skip

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    membership_id: Mapped[UUID]
    customer_id: Mapped[UUID | None]
    town: Mapped[str | None]
    assigned_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    ended_at: Mapped[datetime | None] = mapped_column(TZ)


class FollowUp(UuidPk, Timestamps, Base):
    __tablename__ = "followups"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "customer_id"], ["customers.tenant_id", "customers.id"]),
        ForeignKeyConstraint(["tenant_id", "membership_id"], ["memberships.tenant_id", "memberships.id"]),
        UniqueConstraint("tenant_id", "survey_id"),
        Index("ix_followups_open", "tenant_id", "membership_id", "due_on"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    customer_id: Mapped[UUID]
    membership_id: Mapped[UUID]
    survey_id: Mapped[UUID | None]
    due_on: Mapped[date]
    note: Mapped[str] = mapped_column(server_default="", default="")
    done_at: Mapped[datetime | None] = mapped_column(TZ)
    outcome: Mapped[str | None]
