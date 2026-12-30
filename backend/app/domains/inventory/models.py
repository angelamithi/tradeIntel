"""Stock. Quantities are base units, values are in the base currency.

The ledger (`stock_movements`) is the record; `stock_balances` and `stock_items` are running totals that the same
transaction keeps. Only `ledger.py` writes these tables, see the rules there.
"""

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
from app.domains.catalogue.models import QUANTITY

TZ = DateTime(timezone=True)
MONEY = Numeric(18, 2)
ZERO = text("0")


class Warehouse(UuidPk, Timestamps, Base):
    __tablename__ = "warehouses"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "code"),
        ForeignKeyConstraint(["tenant_id", "branch_id"], ["branches.tenant_id", "branches.id"]),
        Index("ix_warehouses_branch", "tenant_id", "branch_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    branch_id: Mapped[UUID]
    code: Mapped[str]
    name: Mapped[str]
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)
    version: Mapped[int] = mapped_column(server_default="1", default=1)


class Bin(UuidPk, Base):
    """A place in a warehouse. What lies in a hold bin is counted but cannot be reserved or sent."""

    __tablename__ = "bins"
    __table_args__ = (
        UniqueConstraint("tenant_id", "warehouse_id", "id"),
        UniqueConstraint("tenant_id", "warehouse_id", "code"),
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    warehouse_id: Mapped[UUID]
    code: Mapped[str]
    is_hold: Mapped[bool] = mapped_column(server_default="false", default=False)
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)


class StockItem(Base):
    """Everything the organisation holds of one product, also in transit. Its row lock serialises all postings."""

    __tablename__ = "stock_items"
    __table_args__ = (
        CheckConstraint("quantity >= 0 AND value >= 0", name="not_negative"),
        CheckConstraint("quantity > 0 OR value = 0", name="no_value_without_goods"),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    variant_id: Mapped[UUID] = mapped_column(primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY, server_default=ZERO)
    value: Mapped[Decimal] = mapped_column(MONEY, server_default=ZERO)


class StockBatch(UuidPk, Base):
    """Goods that came in together. `layer_*` is what FIFO has not yet used up; weighted average ignores it."""

    __tablename__ = "stock_batches"
    __table_args__ = (
        CheckConstraint("source IN ('receipt', 'opening')", name="source"),
        CheckConstraint("cost_status IN ('missing', 'provisional', 'final')", name="cost_status"),
        CheckConstraint("quantity_in > 0 AND value_in >= 0", name="received"),
        CheckConstraint("layer_quantity >= 0 AND layer_value >= 0", name="layer"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_item_id"], ["goods_receipt_items.tenant_id", "goods_receipt_items.id"]
        ),
        Index("uq_stock_batches_receipt_item", "tenant_id", "receipt_item_id", unique=True),
        Index("ix_stock_batches_variant", "tenant_id", "variant_id", "received_on"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    variant_id: Mapped[UUID]
    number: Mapped[str]
    source: Mapped[str]
    receipt_item_id: Mapped[UUID | None]
    received_on: Mapped[date]
    lot: Mapped[str | None]
    expires_on: Mapped[date | None]
    quantity_in: Mapped[Decimal] = mapped_column(QUANTITY)
    value_in: Mapped[Decimal] = mapped_column(MONEY)
    cost_status: Mapped[str]
    layer_quantity: Mapped[Decimal] = mapped_column(QUANTITY, server_default=ZERO)
    layer_value: Mapped[Decimal] = mapped_column(MONEY, server_default=ZERO)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class StockBalance(Base):
    __tablename__ = "stock_balances"
    __table_args__ = (
        CheckConstraint("reserved >= 0 AND on_hand >= reserved", name="available"),
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["stock_batches.tenant_id", "stock_batches.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "warehouse_id", "bin_id"], ["bins.tenant_id", "bins.warehouse_id", "bins.id"]
        ),
        Index("ix_stock_balances_variant", "tenant_id", "variant_id", "warehouse_id"),
        Index("ix_stock_balances_bin", "tenant_id", "warehouse_id", "bin_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(primary_key=True)
    bin_id: Mapped[UUID] = mapped_column(primary_key=True)
    warehouse_id: Mapped[UUID]
    variant_id: Mapped[UUID]
    on_hand: Mapped[Decimal] = mapped_column(QUANTITY, server_default=ZERO)
    reserved: Mapped[Decimal] = mapped_column(QUANTITY, server_default=ZERO)


class StockMovement(UuidPk, Base):
    """Append-only. Without a bin the goods are in transit, or only the value changed.

    `value` changes the stock value, `expense` is what left it: cost of issued goods, losses, late costs of goods
    that are gone. Phase 7 posts both to the accounts.
    """

    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint("(warehouse_id IS NULL) = (bin_id IS NULL)", name="place"),
        ForeignKeyConstraint(
            ["tenant_id", "variant_id"], ["stock_items.tenant_id", "stock_items.variant_id"]
        ),
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["stock_batches.tenant_id", "stock_batches.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "warehouse_id", "bin_id"], ["bins.tenant_id", "bins.warehouse_id", "bins.id"]
        ),
        Index("ix_stock_movements_page", "tenant_id", "created_at", "id"),
        Index("ix_stock_movements_variant", "tenant_id", "variant_id", "created_at", "id"),
        Index("ix_stock_movements_batch", "tenant_id", "batch_id"),
        Index("ix_stock_movements_reference", "tenant_id", "reference_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    kind: Mapped[str]
    variant_id: Mapped[UUID]
    batch_id: Mapped[UUID]
    warehouse_id: Mapped[UUID | None]
    bin_id: Mapped[UUID | None]
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    value: Mapped[Decimal] = mapped_column(MONEY)
    expense: Mapped[Decimal] = mapped_column(MONEY)
    method: Mapped[str]
    reference_kind: Mapped[str]
    reference_id: Mapped[UUID]
    reference_number: Mapped[str]
    note: Mapped[str] = mapped_column(server_default="", default="")
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # The moment of the line, not of the transaction, so that the ledger reads in the order things happened.
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.clock_timestamp())


class Reservation(UuidPk, Base):
    __tablename__ = "reservations"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'released', 'expired')", name="status"),
        CheckConstraint("quantity > 0", name="quantity"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        ForeignKeyConstraint(["tenant_id", "customer_id"], ["customers.tenant_id", "customers.id"]),
        Index("ix_reservations_page", "tenant_id", "created_at", "id"),
        Index(
            "ix_reservations_expiry", "tenant_id", "expires_on", postgresql_where=text("status = 'active'")
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    variant_id: Mapped[UUID]
    warehouse_id: Mapped[UUID]
    customer_id: Mapped[UUID | None]
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    note: Mapped[str]
    expires_on: Mapped[date]
    status: Mapped[str]
    close_reason: Mapped[str | None]
    closed_at: Mapped[datetime | None] = mapped_column(TZ)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class ReservationLine(Base):
    __tablename__ = "reservation_lines"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity"),
        ForeignKeyConstraint(["tenant_id", "reservation_id"], ["reservations.tenant_id", "reservations.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "batch_id", "bin_id"],
            ["stock_balances.tenant_id", "stock_balances.batch_id", "stock_balances.bin_id"],
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    reservation_id: Mapped[UUID] = mapped_column(primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(primary_key=True)
    bin_id: Mapped[UUID] = mapped_column(primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)


class Adjustment(UuidPk, Base):
    __tablename__ = "stock_adjustments"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('opening', 'found', 'damage', 'loss', 'supplier_return', 'internal_use')", name="kind"
        ),
        CheckConstraint("status IN ('submitted', 'approved', 'rejected', 'cancelled')", name="status"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        Index("ix_stock_adjustments_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    warehouse_id: Mapped[UUID]
    kind: Mapped[str]
    reason: Mapped[str]
    status: Mapped[str]
    submitted_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    decision_note: Mapped[str | None]


class AdjustmentItem(UuidPk, Base):
    __tablename__ = "stock_adjustment_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity"),
        CheckConstraint("(batch_id IS NULL) = (unit_cost IS NOT NULL)", name="new_goods_have_a_cost"),
        ForeignKeyConstraint(
            ["tenant_id", "adjustment_id"], ["stock_adjustments.tenant_id", "stock_adjustments.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["stock_batches.tenant_id", "stock_batches.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "warehouse_id", "bin_id"], ["bins.tenant_id", "bins.warehouse_id", "bins.id"]
        ),
        Index("ix_stock_adjustment_items_adjustment", "tenant_id", "adjustment_id"),
    )

    tenant_id: Mapped[UUID]
    adjustment_id: Mapped[UUID]
    position: Mapped[int]
    variant_id: Mapped[UUID]
    batch_id: Mapped[UUID | None]
    warehouse_id: Mapped[UUID]
    bin_id: Mapped[UUID]
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)  # Always above zero; the kind gives the direction
    unit_cost: Mapped[Decimal | None] = mapped_column(QUANTITY)
    lot: Mapped[str | None]
    expires_on: Mapped[date | None]


class Transfer(UuidPk, Base):
    __tablename__ = "transfers"
    __table_args__ = (
        CheckConstraint("status IN ('requested', 'in_transit', 'received', 'cancelled')", name="status"),
        CheckConstraint("from_warehouse_id <> to_warehouse_id", name="two_places"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "from_warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        ForeignKeyConstraint(["tenant_id", "to_warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        Index("ix_transfers_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    from_warehouse_id: Mapped[UUID]
    to_warehouse_id: Mapped[UUID]
    status: Mapped[str]
    note: Mapped[str] = mapped_column(server_default="", default="")
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    sent_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    sent_at: Mapped[datetime | None] = mapped_column(TZ)
    received_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))  # Last person who received
    closed_at: Mapped[datetime | None] = mapped_column(TZ)
    loss_reason: Mapped[str | None]


class TransferLine(Base):
    """What was asked for."""

    __tablename__ = "transfer_lines"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity"),
        ForeignKeyConstraint(["tenant_id", "transfer_id"], ["transfers.tenant_id", "transfers.id"]),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    transfer_id: Mapped[UUID] = mapped_column(primary_key=True)
    variant_id: Mapped[UUID] = mapped_column(primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)


class TransferItem(UuidPk, Base):
    """What was sent, by batch. Sent minus received minus lost is in transit."""

    __tablename__ = "transfer_items"
    __table_args__ = (
        CheckConstraint("sent > 0 AND received >= 0 AND lost >= 0 AND received + lost <= sent", name="moved"),
        ForeignKeyConstraint(["tenant_id", "transfer_id"], ["transfers.tenant_id", "transfers.id"]),
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["stock_batches.tenant_id", "stock_batches.id"]),
        Index("ix_transfer_items_transfer", "tenant_id", "transfer_id"),
        Index("ix_transfer_items_variant", "tenant_id", "variant_id"),
        Index("ix_transfer_items_batch", "tenant_id", "batch_id"),
    )

    tenant_id: Mapped[UUID]
    transfer_id: Mapped[UUID]
    variant_id: Mapped[UUID]
    batch_id: Mapped[UUID]
    sent: Mapped[Decimal] = mapped_column(QUANTITY)
    received: Mapped[Decimal] = mapped_column(QUANTITY, server_default=ZERO, default=Decimal(0))
    lost: Mapped[Decimal] = mapped_column(QUANTITY, server_default=ZERO, default=Decimal(0))


class Stocktake(UuidPk, Base):
    __tablename__ = "stocktakes"
    __table_args__ = (
        CheckConstraint("status IN ('counting', 'submitted', 'approved', 'cancelled')", name="status"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        Index("ix_stocktakes_page", "tenant_id", "created_at", "id"),
        Index(
            "uq_stocktakes_open", "tenant_id", "warehouse_id", unique=True,
            postgresql_where=text("status IN ('counting', 'submitted')"),
        ),
    )  # fmt: skip

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    warehouse_id: Mapped[UUID]
    status: Mapped[str]
    note: Mapped[str] = mapped_column(server_default="", default="")
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    submitted_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    decision_note: Mapped[str | None]


class StocktakeLine(UuidPk, Base):
    """`expected` is what the books said at the moment of the count, so later movements do not look like losses."""

    __tablename__ = "stocktake_lines"
    __table_args__ = (
        CheckConstraint("(counted IS NULL) = (expected IS NULL)", name="counted"),
        CheckConstraint("counted >= 0", name="not_negative"),
        UniqueConstraint("tenant_id", "stocktake_id", "batch_id", "bin_id"),
        ForeignKeyConstraint(["tenant_id", "stocktake_id"], ["stocktakes.tenant_id", "stocktakes.id"]),
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["stock_batches.tenant_id", "stock_batches.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "warehouse_id", "bin_id"], ["bins.tenant_id", "bins.warehouse_id", "bins.id"]
        ),
    )

    tenant_id: Mapped[UUID]
    stocktake_id: Mapped[UUID]
    variant_id: Mapped[UUID]
    batch_id: Mapped[UUID]
    warehouse_id: Mapped[UUID]
    bin_id: Mapped[UUID]
    expected: Mapped[Decimal | None] = mapped_column(QUANTITY)
    counted: Mapped[Decimal | None] = mapped_column(QUANTITY)
    counted_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    counted_at: Mapped[datetime | None] = mapped_column(TZ)


class ReorderRule(Base):
    __tablename__ = "reorder_rules"
    __table_args__ = (
        CheckConstraint("minimum > 0 AND target >= minimum", name="levels"),
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        Index("ix_reorder_rules_variant", "tenant_id", "variant_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    warehouse_id: Mapped[UUID] = mapped_column(primary_key=True)
    variant_id: Mapped[UUID] = mapped_column(primary_key=True)
    minimum: Mapped[Decimal] = mapped_column(QUANTITY)
    target: Mapped[Decimal] = mapped_column(QUANTITY)
