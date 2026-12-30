from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    Numeric,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk
from app.domains.catalogue.models import MONEY, QUANTITY

TZ = DateTime(timezone=True)


class Survey(UuidPk, Timestamps, Base):
    """One visit to one business. The device chooses the ID, so sending it twice cannot create two."""

    __tablename__ = "surveys"
    __table_args__ = (
        CheckConstraint("status IN ('submitted', 'approved', 'rejected')", name="status"),
        CheckConstraint("source IN ('web', 'native')", name="source"),
        CheckConstraint("(status = 'rejected') = (rejection_reason IS NOT NULL)", name="rejection_reason"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "customer_id"], ["customers.tenant_id", "customers.id"]),
        ForeignKeyConstraint(["tenant_id", "membership_id"], ["memberships.tenant_id", "memberships.id"]),
        ForeignKeyConstraint(["tenant_id", "branch_id"], ["branches.tenant_id", "branches.id"]),
        Index("ix_surveys_page", "tenant_id", "created_at", "id"),
        Index("ix_surveys_status", "tenant_id", "status", "created_at"),
        Index("ix_surveys_marketer", "tenant_id", "membership_id", "created_at"),
        Index("ix_surveys_customer", "tenant_id", "customer_id", "visited_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    customer_id: Mapped[UUID]
    membership_id: Mapped[UUID]
    branch_id: Mapped[UUID | None]
    status: Mapped[str]
    revision: Mapped[int]
    content_hash: Mapped[str]
    visited_at: Mapped[datetime] = mapped_column(TZ)
    notes: Mapped[str] = mapped_column(server_default="", default="")
    flags: Mapped[list[str]] = mapped_column(JSONB, server_default="[]", default=list)
    source: Mapped[str]
    schema_version: Mapped[int]
    submitted_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    reviewed_at: Mapped[datetime | None] = mapped_column(TZ)
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    rejection_reason: Mapped[str | None]


class Observation(UuidPk, Timestamps, Base):
    """What one buyer said about one product. Corrections add rows; the earlier ones stay as superseded."""

    __tablename__ = "observations"
    __table_args__ = (
        CheckConstraint("num_nonnulls(variant_id, product_text) = 1", name="one_product"),
        CheckConstraint("tax_basis IN ('included', 'excluded', 'unknown')", name="tax_basis"),
        CheckConstraint("price_level IN ('retail', 'wholesale')", name="price_level"),
        CheckConstraint("commitment IN ('none', 'verbal', 'written', 'deposit')", name="commitment"),
        CheckConstraint(
            "coalesce(buying_price, 0) >= 0 AND coalesce(selling_price, 0) >= 0 AND coalesce(target_price, 0) >= 0",
            name="prices_not_negative",
        ),
        CheckConstraint("units_per_pack > 0", name="pack_positive"),
        CheckConstraint("willingness BETWEEN 1 AND 5", name="willingness_range"),
        CheckConstraint("quality BETWEEN 1 AND 5", name="quality_range"),
        ForeignKeyConstraint(["tenant_id", "survey_id"], ["surveys.tenant_id", "surveys.id"]),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        ForeignKeyConstraint(["tenant_id", "category_id"], ["categories.tenant_id", "categories.id"]),
        Index("ix_observations_survey", "tenant_id", "survey_id"),
        Index(
            "ix_observations_variant", "tenant_id", "variant_id", "created_at",
            postgresql_where=text("superseded_at IS NULL"),
        ),
        Index("ix_observations_page", "tenant_id", "created_at", "id"),
    )  # fmt: skip

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    survey_id: Mapped[UUID]
    revision: Mapped[int]
    superseded_at: Mapped[datetime | None] = mapped_column(TZ)
    category_id: Mapped[UUID]
    variant_id: Mapped[UUID | None]
    product_text: Mapped[str | None]
    brand_text: Mapped[str | None]
    supplier_text: Mapped[str | None]
    currency: Mapped[str] = mapped_column(CHAR(3))
    tax_basis: Mapped[str]
    price_level: Mapped[str]
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    # Base units in one priced unit, as it was when recorded. Later catalogue edits do not change history.
    units_per_pack: Mapped[Decimal] = mapped_column(QUANTITY)
    base_unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    buying_price: Mapped[Decimal | None] = mapped_column(MONEY)
    selling_price: Mapped[Decimal | None] = mapped_column(MONEY)
    target_price: Mapped[Decimal | None] = mapped_column(MONEY)
    # Per base unit in the tenant's base currency. Null when no exchange rate was known; never guessed.
    base_currency: Mapped[str] = mapped_column(CHAR(3))
    exchange_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    normal_buying_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    normal_selling_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    normal_target_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    # An estimate by the buyer, in priced units. It is not an order.
    monthly_demand: Mapped[Decimal | None] = mapped_column(QUANTITY)
    purchase_frequency: Mapped[str | None]
    payment_terms: Mapped[str | None]
    quality: Mapped[int | None]
    pain_points: Mapped[str] = mapped_column(server_default="", default="")
    willingness: Mapped[int | None]
    commitment: Mapped[str]
    commitment_note: Mapped[str | None]


class ApprovalEvent(UuidPk, Base):
    """History of the review. Append-only."""

    __tablename__ = "approval_events"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "survey_id"], ["surveys.tenant_id", "surveys.id"]),
        Index("ix_approval_events_survey", "tenant_id", "survey_id", "created_at"),
    )

    tenant_id: Mapped[UUID]
    survey_id: Mapped[UUID]
    revision: Mapped[int]
    from_status: Mapped[str | None]
    to_status: Mapped[str]
    actor_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class Attachment(UuidPk, Base):
    """Photo metadata. The bytes are in AttachmentBlob, so that listing never reads them (ADR-0013)."""

    __tablename__ = "attachments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "survey_id"], ["surveys.tenant_id", "surveys.id"]),
        Index("ix_attachments_survey", "tenant_id", "survey_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    survey_id: Mapped[UUID]
    uploaded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # Hash of the upload as sent, to recognise a repeated upload.
    source_sha256: Mapped[str]
    byte_size: Mapped[int]
    width: Mapped[int]
    height: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class AttachmentBlob(Base):
    __tablename__ = "attachment_blobs"
    __table_args__ = (
        CheckConstraint("octet_length(content) <= 2097152", name="content_size"),
        ForeignKeyConstraint(
            ["tenant_id", "attachment_id"], ["attachments.tenant_id", "attachments.id"], ondelete="CASCADE"
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    attachment_id: Mapped[UUID] = mapped_column(primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    thumbnail: Mapped[bytes] = mapped_column(LargeBinary)
