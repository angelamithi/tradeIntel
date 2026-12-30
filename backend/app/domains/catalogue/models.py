from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk

QUANTITY = Numeric(18, 6)
MONEY = Numeric(18, 4)


class Unit(Base):
    """Global list of units. Physical units have a fixed factor to the base unit of their dimension. Packaging
    units (carton, bale...) have none: what they hold depends on the product, see UnitConversion."""

    __tablename__ = "units"

    code: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    dimension: Mapped[str]
    factor: Mapped[Decimal | None] = mapped_column(Numeric(18, 9))


class Category(UuidPk, Timestamps, Base):
    __tablename__ = "categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        Index("uq_categories_tenant_id_lower_name", "tenant_id", text("lower(name)"), unique=True),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str]
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)
    version: Mapped[int] = mapped_column(server_default="1", default=1)


class AttributeDefinition(UuidPk, Base):
    __tablename__ = "attribute_definitions"
    __table_args__ = (
        CheckConstraint("data_type IN ('text', 'number', 'boolean', 'choice')", name="data_type"),
        ForeignKeyConstraint(["tenant_id", "category_id"], ["categories.tenant_id", "categories.id"]),
        UniqueConstraint("tenant_id", "category_id", "code"),
    )

    tenant_id: Mapped[UUID]
    category_id: Mapped[UUID]
    code: Mapped[str]
    label: Mapped[str]
    data_type: Mapped[str]
    unit_label: Mapped[str | None]
    choices: Mapped[list[str]] = mapped_column(JSONB, server_default="[]", default=list)
    required: Mapped[bool]
    position: Mapped[int]


class Brand(UuidPk, Timestamps, Base):
    __tablename__ = "brands"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        Index("uq_brands_tenant_id_lower_name", "tenant_id", text("lower(name)"), unique=True),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str]


class Product(UuidPk, Timestamps, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "category_id"], ["categories.tenant_id", "categories.id"]),
        Index("uq_products_tenant_id_lower_name", "tenant_id", text("lower(name)"), unique=True),
        Index("ix_products_page", "tenant_id", "created_at", "id"),
        Index("ix_products_category", "tenant_id", "category_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    category_id: Mapped[UUID]
    name: Mapped[str]
    description: Mapped[str] = mapped_column(server_default="", default="")
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)
    version: Mapped[int] = mapped_column(server_default="1", default=1)


class Variant(UuidPk, Timestamps, Base):
    """What is counted, priced and stocked. Attribute values are checked against the category's definitions."""

    __tablename__ = "variants"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "sku"),
        ForeignKeyConstraint(["tenant_id", "product_id"], ["products.tenant_id", "products.id"]),
        ForeignKeyConstraint(["tenant_id", "brand_id"], ["brands.tenant_id", "brands.id"]),
        Index("ix_variants_product", "tenant_id", "product_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    product_id: Mapped[UUID]
    brand_id: Mapped[UUID | None]
    name: Mapped[str]
    sku: Mapped[str]
    base_unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    # Customs classification, decided by a person. Never suggested by the software.
    hs_code: Mapped[str | None]
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}", default=dict)
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)
    version: Mapped[int] = mapped_column(server_default="1", default=1)


class Barcode(Base):
    __tablename__ = "barcodes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"], ondelete="CASCADE"
        ),
        Index("ix_barcodes_variant", "tenant_id", "variant_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(primary_key=True)
    variant_id: Mapped[UUID]


class UnitConversion(Base):
    """How many base units one pack of this variant holds."""

    __tablename__ = "unit_conversions"
    __table_args__ = (
        CheckConstraint("factor > 0", name="factor_positive"),
        ForeignKeyConstraint(
            ["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"], ondelete="CASCADE"
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    variant_id: Mapped[UUID] = mapped_column(primary_key=True)
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"), primary_key=True)
    factor: Mapped[Decimal] = mapped_column(QUANTITY)


class ExchangeRate(UuidPk, Timestamps, Base):
    """Entered by the tenant. The application never invents a rate."""

    __tablename__ = "exchange_rates"
    __table_args__ = (
        CheckConstraint("rate > 0", name="rate_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        UniqueConstraint("tenant_id", "currency", "base_currency", "effective_on"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    currency: Mapped[str] = mapped_column(CHAR(3))
    base_currency: Mapped[str] = mapped_column(CHAR(3))
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    effective_on: Mapped[date]
    source: Mapped[str]
