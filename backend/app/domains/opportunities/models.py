from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Numeric, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, UuidPk
from app.domains.catalogue.models import MONEY

TZ = DateTime(timezone=True)


class ScoringSetup(Base):
    """Weights and planning assumptions. Every change is a new version, so an old result can be explained."""

    __tablename__ = "scoring_setups"

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    weights: Mapped[dict[str, Any]] = mapped_column(JSONB)
    scenarios: Mapped[dict[str, Any]] = mapped_column(JSONB)
    sales_tax_percent: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    stock_days: Mapped[int]
    capital_available: Mapped[Decimal | None] = mapped_column(MONEY)
    monthly_profit_target: Mapped[Decimal | None] = mapped_column(MONEY)
    monthly_fixed_costs: Mapped[Decimal | None] = mapped_column(MONEY)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class ProductRating(Base):
    """Judgements by a person that no survey can measure."""

    __tablename__ = "product_ratings"
    __table_args__ = (
        CheckConstraint("competition BETWEEN 1 AND 5", name="competition_range"),
        CheckConstraint("handling BETWEEN 1 AND 5", name="handling_range"),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    variant_id: Mapped[UUID] = mapped_column(primary_key=True)
    competition: Mapped[int | None]
    handling: Mapped[int | None]
    note: Mapped[str] = mapped_column(server_default="", default="")
    updated_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now(), onupdate=func.now())


class OpportunitySnapshot(UuidPk, Base):
    """A ranking as it was, with all inputs. Never changed."""

    __tablename__ = "opportunity_snapshots"
    __table_args__ = (Index("ix_opportunity_snapshots_page", "tenant_id", "created_at", "id"),)

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str]
    formula_version: Mapped[int]
    setup_version: Mapped[int]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
