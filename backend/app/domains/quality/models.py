from datetime import date, datetime
from typing import Any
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk


class Sample(UuidPk, Timestamps, Base):
    __tablename__ = "samples"
    __table_args__ = (
        CheckConstraint(
            "status IN ('requested', 'received', 'passed', 'failed', 'cancelled')", name="status"
        ),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "supplier_id"], ["suppliers.tenant_id", "suppliers.id"]),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        Index("ix_samples_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    supplier_id: Mapped[UUID]
    variant_id: Mapped[UUID]
    status: Mapped[str]
    requested_on: Mapped[date]
    received_on: Mapped[date | None]
    note: Mapped[str] = mapped_column(server_default="", default="")
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))


class Inspection(UuidPk, Base):
    """What a person found when checking a sample or received goods. Append-only."""

    __tablename__ = "inspections"
    __table_args__ = (
        CheckConstraint("num_nonnulls(sample_id, receipt_item_id) = 1", name="one_subject"),
        CheckConstraint("result IN ('passed', 'failed')", name="result"),
        CheckConstraint("checked_units > 0 AND defective_units BETWEEN 0 AND checked_units", name="units"),
        ForeignKeyConstraint(["tenant_id", "sample_id"], ["samples.tenant_id", "samples.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_item_id"], ["goods_receipt_items.tenant_id", "goods_receipt_items.id"]
        ),
        Index("ix_inspections_sample", "tenant_id", "sample_id"),
        Index("ix_inspections_receipt_item", "tenant_id", "receipt_item_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    sample_id: Mapped[UUID | None]
    receipt_item_id: Mapped[UUID | None]
    result: Mapped[str]
    checked_on: Mapped[date]
    checked_units: Mapped[int]
    defective_units: Mapped[int]
    # Measured values by attribute code, beside what the catalogue asked for on that day
    measurements: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]", default=list)
    note: Mapped[str]
    inspected_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
