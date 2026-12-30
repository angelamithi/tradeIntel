from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CHAR,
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk
from app.domains.catalogue.models import MONEY, QUANTITY

TZ = DateTime(timezone=True)
MODES = ("sea", "air", "road", "rail", "courier", "local")
STATES = ("planned", "in_transit", "arrived", "cleared", "delivered", "closed", "cancelled")
EVENTS = (
    "booked", "departed", "transhipped", "delayed", "arrived", "customs_entry", "customs_query",
    "customs_released", "delivered", "note",
)  # fmt: skip
COSTS = (
    "origin_handling", "freight", "insurance", "duty", "levy", "vat", "clearance", "port_charges",
    "local_transport", "bank_fees", "inspection", "other",
)  # fmt: skip


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ('" + "', '".join(values) + "')"


class Shipment(UuidPk, Timestamps, Base):
    """Status and actual dates follow from the events, see service.refresh."""

    __tablename__ = "shipments"
    __table_args__ = (
        CheckConstraint(_one_of("mode", MODES), name="mode"),
        CheckConstraint(_one_of("status", STATES), name="status"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        Index("ix_shipments_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    mode: Mapped[str]
    status: Mapped[str]
    customs_status: Mapped[str]
    version: Mapped[int]
    carrier: Mapped[str] = mapped_column(server_default="", default="")
    # Bill of lading, airway bill or waybill, and container numbers
    transport_reference: Mapped[str] = mapped_column(server_default="", default="")
    containers: Mapped[str] = mapped_column(server_default="", default="")
    customs_reference: Mapped[str] = mapped_column(server_default="", default="")
    origin: Mapped[str] = mapped_column(server_default="", default="")
    destination: Mapped[str] = mapped_column(server_default="", default="")
    expected_departure: Mapped[date | None]
    expected_arrival: Mapped[date | None]
    departed_on: Mapped[date | None]
    arrived_on: Mapped[date | None]
    delivered_on: Mapped[date | None]
    # Base currency per unit of each order currency, when the accountant sets it instead of the rate on arrival
    goods_rates: Mapped[dict[str, str]] = mapped_column(JSONB, server_default="{}", default=dict)
    goods_rates_note: Mapped[str] = mapped_column(server_default="", default="")
    # False once a costing is approved. Opening it again needs a reason and leads to an adjustment.
    costing_open: Mapped[bool] = mapped_column(server_default="true", default=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))


class ShipmentItem(UuidPk, Base):
    __tablename__ = "shipment_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("weight_kg > 0 AND volume_m3 > 0", name="size_positive"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "shipment_id", "order_item_id"),
        ForeignKeyConstraint(["tenant_id", "shipment_id"], ["shipments.tenant_id", "shipments.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "order_item_id"], ["purchase_order_items.tenant_id", "purchase_order_items.id"]
        ),
        Index("ix_shipment_items_order_item", "tenant_id", "order_item_id"),
    )

    tenant_id: Mapped[UUID]
    shipment_id: Mapped[UUID]
    order_item_id: Mapped[UUID]
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)  # Base units
    weight_kg: Mapped[Decimal | None] = mapped_column(QUANTITY)  # Of the whole line
    volume_m3: Mapped[Decimal | None] = mapped_column(QUANTITY)


class ShipmentEvent(UuidPk, Base):
    """Milestones. A wrong one is voided, and the shipment's state is worked out again."""

    __tablename__ = "shipment_events"
    __table_args__ = (
        CheckConstraint(_one_of("kind", EVENTS), name="kind"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "shipment_id"], ["shipments.tenant_id", "shipments.id"]),
        Index("ix_shipment_events_shipment", "tenant_id", "shipment_id", "occurred_on"),
    )

    tenant_id: Mapped[UUID]
    shipment_id: Mapped[UUID]
    kind: Mapped[str]
    occurred_on: Mapped[date]
    place: Mapped[str] = mapped_column(server_default="", default="")
    note: Mapped[str] = mapped_column(server_default="", default="")
    recorded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.clock_timestamp())
    voided_at: Mapped[datetime | None] = mapped_column(TZ)
    void_reason: Mapped[str | None]


class CostComponent(UuidPk, Base):
    """An estimate or a real cost of a shipment. Amounts are never edited: void a wrong one and add it again."""

    __tablename__ = "cost_components"
    __table_args__ = (
        CheckConstraint(_one_of("kind", COSTS), name="kind"),
        CheckConstraint("stage IN ('estimate', 'actual')", name="stage"),
        CheckConstraint("allocation IN ('value', 'quantity', 'weight', 'volume')", name="allocation"),
        CheckConstraint("amount > 0 AND exchange_rate > 0 AND base_amount >= 0", name="amounts"),
        CheckConstraint("replaces_id IS NULL OR stage = 'actual'", name="replaces"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "shipment_id"], ["shipments.tenant_id", "shipments.id"]),
        ForeignKeyConstraint(["tenant_id", "order_id"], ["purchase_orders.tenant_id", "purchase_orders.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "replaces_id"], ["cost_components.tenant_id", "cost_components.id"]
        ),
        Index("ix_cost_components_shipment", "tenant_id", "shipment_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    shipment_id: Mapped[UUID]
    order_id: Mapped[UUID | None]  # Only for the goods of this order. Null means for the whole shipment
    kind: Mapped[str]
    description: Mapped[str]
    stage: Mapped[str]
    replaces_id: Mapped[UUID | None]  # The estimate that this real cost settles
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(CHAR(3))
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(18, 8))  # Snapshot
    base_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    # Recoverable tax is money that has to be found, but it is not part of the cost of the goods.
    recoverable: Mapped[bool]
    allocation: Mapped[str]
    incurred_on: Mapped[date]
    evidence: Mapped[str] = mapped_column(server_default="", default="")  # Invoice or entry number
    # Why it is charged although the delivery terms already include it
    outside_terms_note: Mapped[str | None]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    voided_at: Mapped[datetime | None] = mapped_column(TZ)
    void_reason: Mapped[str | None]


class ChargeRate(UuidPk, Base):
    """A duty, levy or tax rate entered by the organisation with its source. The software ships with none."""

    __tablename__ = "charge_rates"
    __table_args__ = (
        CheckConstraint("kind IN ('duty', 'levy', 'vat')", name="kind"),
        CheckConstraint("basis IN ('customs_value', 'customs_value_and_charges')", name="basis"),
        CheckConstraint("percent BETWEEN 0 AND 1000", name="percent_range"),
        CheckConstraint("hs_code ~ '^[0-9]{4,12}$'", name="hs_code_format"),
        UniqueConstraint("tenant_id", "id"),
        Index("ix_charge_rates_lookup", "tenant_id", "hs_code", "effective_from"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    hs_code: Mapped[str | None]  # Null: applies to all goods
    kind: Mapped[str]
    name: Mapped[str]
    percent: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    basis: Mapped[str]
    effective_from: Mapped[date]
    effective_to: Mapped[date | None]
    source: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    withdrawn_at: Mapped[datetime | None] = mapped_column(TZ)


class LandedCost(UuidPk, Base):
    """A costing of a shipment. Version 1 is the first; later ones are adjustments. Figures are never changed."""

    __tablename__ = "landed_costs"
    __table_args__ = (
        CheckConstraint("status IN ('submitted', 'approved', 'rejected', 'superseded')", name="status"),
        CheckConstraint("loss_treatment IN ('absorb', 'expense')", name="loss_treatment"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "shipment_id", "version"),
        ForeignKeyConstraint(["tenant_id", "shipment_id"], ["shipments.tenant_id", "shipments.id"]),
        Index(
            "uq_landed_costs_open", "tenant_id", "shipment_id", unique=True,
            postgresql_where=text("status = 'submitted'"),
        ),
        Index(
            "uq_landed_costs_approved", "tenant_id", "shipment_id", unique=True,
            postgresql_where=text("status = 'approved'"),
        ),
    )  # fmt: skip

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    shipment_id: Mapped[UUID]
    version: Mapped[int]
    status: Mapped[str]
    formula_version: Mapped[int]
    base_currency: Mapped[str] = mapped_column(CHAR(3))
    loss_treatment: Mapped[str]
    note: Mapped[str] = mapped_column(server_default="", default="")
    total: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)  # All inputs and allocations
    submitted_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    decision_note: Mapped[str | None]


class LandedCostLine(UuidPk, Base):
    """Cost per product of one costing, for stock valuation in Phase 5."""

    __tablename__ = "landed_cost_lines"
    __table_args__ = (
        UniqueConstraint("tenant_id", "landed_cost_id", "shipment_item_id"),
        ForeignKeyConstraint(["tenant_id", "landed_cost_id"], ["landed_costs.tenant_id", "landed_costs.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "shipment_item_id"], ["shipment_items.tenant_id", "shipment_items.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        Index("ix_landed_cost_lines_variant", "tenant_id", "variant_id"),
    )

    tenant_id: Mapped[UUID]
    landed_cost_id: Mapped[UUID]
    shipment_item_id: Mapped[UUID]
    variant_id: Mapped[UUID]
    accepted: Mapped[Decimal] = mapped_column(QUANTITY)
    goods: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    charges: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    written_off: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    inventory_value: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    unit_cost: Mapped[Decimal | None] = mapped_column(QUANTITY)
