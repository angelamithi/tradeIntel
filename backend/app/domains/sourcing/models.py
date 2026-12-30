from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk
from app.domains.catalogue.models import MONEY, QUANTITY

INCOTERMS = ("EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP", "LOCAL")


class Supplier(UuidPk, Timestamps, Base):
    """Name and country only. Contact people, documents and orders come with procurement in Phase 4."""

    __tablename__ = "suppliers"
    __table_args__ = (
        CheckConstraint("country_code ~ '^[A-Z]{2}$'", name="country_format"),
        UniqueConstraint("tenant_id", "id"),
        Index("uq_suppliers_tenant_id_lower_name", "tenant_id", text("lower(name)"), unique=True),
        Index("ix_suppliers_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str]
    country_code: Mapped[str] = mapped_column(CHAR(2))
    notes: Mapped[str] = mapped_column(server_default="", default="")
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)
    version: Mapped[int] = mapped_column(server_default="1", default=1)


class SupplierQuote(UuidPk, Timestamps, Base):
    """What a supplier offered on a day. A new offer is a new row; an old one can only be withdrawn."""

    __tablename__ = "supplier_quotes"
    __table_args__ = (
        CheckConstraint(
            "unit_price > 0 AND units_per_pack > 0 AND minimum_order > 0", name="amounts_positive"
        ),
        CheckConstraint("extra_cost_per_unit >= 0", name="extra_not_negative"),
        CheckConstraint("lead_time_days BETWEEN 0 AND 365", name="lead_time_range"),
        CheckConstraint("incoterm IN ('" + "', '".join(INCOTERMS) + "')", name="incoterm"),
        ForeignKeyConstraint(["tenant_id", "supplier_id"], ["suppliers.tenant_id", "suppliers.id"]),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        UniqueConstraint("tenant_id", "id"),
        Index(
            "ix_supplier_quotes_variant",
            "tenant_id",
            "variant_id",
            postgresql_where=text("withdrawn_at IS NULL"),
        ),
        Index("ix_supplier_quotes_supplier", "tenant_id", "supplier_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    supplier_id: Mapped[UUID]
    variant_id: Mapped[UUID]
    quoted_on: Mapped[date]
    valid_until: Mapped[date | None]
    currency: Mapped[str] = mapped_column(CHAR(3))
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    units_per_pack: Mapped[Decimal] = mapped_column(QUANTITY)
    unit_price: Mapped[Decimal] = mapped_column(MONEY)
    minimum_order: Mapped[Decimal] = mapped_column(QUANTITY)  # In priced units
    incoterm: Mapped[str]
    named_place: Mapped[str] = mapped_column(server_default="", default="")
    lead_time_days: Mapped[int]
    payment_terms: Mapped[str] = mapped_column(server_default="", default="")
    # Everything not in the price: freight, insurance, duty, clearance, local transport. Entered by a person, per
    # base unit in the base currency. Null means nobody has estimated it, which is not the same as zero.
    extra_cost_per_unit: Mapped[Decimal | None] = mapped_column(QUANTITY)
    base_currency: Mapped[str] = mapped_column(CHAR(3))
    extra_cost_note: Mapped[str] = mapped_column(server_default="", default="")
    meets_specification: Mapped[bool | None]
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))


class SupplierContact(UuidPk, Timestamps, Base):
    """People at a supplier: a name or role and one way to reach them. Deleted by retention (ADR-0019)."""

    __tablename__ = "supplier_contacts"
    __table_args__ = (
        CheckConstraint("num_nonnulls(name, job_role) > 0", name="who"),
        ForeignKeyConstraint(["tenant_id", "supplier_id"], ["suppliers.tenant_id", "suppliers.id"]),
        Index("ix_supplier_contacts_supplier", "tenant_id", "supplier_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    supplier_id: Mapped[UUID]
    name: Mapped[str | None]
    job_role: Mapped[str | None]
    email: Mapped[str | None]
    phone: Mapped[str | None]
