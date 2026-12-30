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


class DocumentSequence(Base):
    """Gapless numbers per organisation, kind and year. The row lock lasts until the document is committed."""

    __tablename__ = "document_sequences"

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(primary_key=True)
    last_number: Mapped[int]


class Requisition(UuidPk, Timestamps, Base):
    __tablename__ = "requisitions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('submitted', 'approved', 'rejected', 'ordered', 'cancelled')", name="status"
        ),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        Index("ix_requisitions_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    status: Mapped[str]
    reason: Mapped[str]
    needed_by: Mapped[date | None]
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    decision_note: Mapped[str | None]


class RequisitionItem(UuidPk, Base):
    __tablename__ = "requisition_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        ForeignKeyConstraint(["tenant_id", "requisition_id"], ["requisitions.tenant_id", "requisitions.id"]),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        UniqueConstraint("tenant_id", "requisition_id", "variant_id"),
    )

    tenant_id: Mapped[UUID]
    requisition_id: Mapped[UUID]
    variant_id: Mapped[UUID]
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)  # Base units


ORDER_STATES = (
    "draft", "pending", "approved", "confirmed", "partially_received", "received", "closed", "cancelled",
)  # fmt: skip


class PurchaseOrder(UuidPk, Timestamps, Base):
    """Changing an approved order makes it a draft again under a new revision, which needs a new approval."""

    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint("status IN ('" + "', '".join(ORDER_STATES) + "')", name="status"),
        CheckConstraint("discount >= 0", name="discount_not_negative"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "supplier_id"], ["suppliers.tenant_id", "suppliers.id"]),
        ForeignKeyConstraint(["tenant_id", "requisition_id"], ["requisitions.tenant_id", "requisitions.id"]),
        Index("ix_purchase_orders_page", "tenant_id", "created_at", "id"),
        Index("ix_purchase_orders_supplier", "tenant_id", "supplier_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    supplier_id: Mapped[UUID]
    requisition_id: Mapped[UUID | None]
    status: Mapped[str]
    revision: Mapped[int]
    version: Mapped[int]
    currency: Mapped[str] = mapped_column(CHAR(3))
    discount: Mapped[Decimal] = mapped_column(MONEY, server_default="0")
    incoterm: Mapped[str]
    named_place: Mapped[str] = mapped_column(server_default="", default="")
    payment_terms: Mapped[str] = mapped_column(server_default="", default="")
    deposit_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    expected_on: Mapped[date | None]
    notes: Mapped[str] = mapped_column(server_default="", default="")
    # The last person who changed or submitted it. That person cannot approve it.
    prepared_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(TZ)
    confirmed_on: Mapped[date | None]
    supplier_reference: Mapped[str | None]


class PurchaseOrderItem(UuidPk, Base):
    __tablename__ = "purchase_order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0 AND units_per_pack > 0", name="quantity_positive"),
        CheckConstraint("unit_price >= 0", name="price_not_negative"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "order_id"], ["purchase_orders.tenant_id", "purchase_orders.id"]),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        ForeignKeyConstraint(["tenant_id", "quote_id"], ["supplier_quotes.tenant_id", "supplier_quotes.id"]),
        Index("ix_purchase_order_items_order", "tenant_id", "order_id"),
        Index("ix_purchase_order_items_variant", "tenant_id", "variant_id"),
    )

    tenant_id: Mapped[UUID]
    order_id: Mapped[UUID]
    variant_id: Mapped[UUID]
    quote_id: Mapped[UUID | None]
    position: Mapped[int]
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    units_per_pack: Mapped[Decimal] = mapped_column(QUANTITY)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)  # In ordered units
    unit_price: Mapped[Decimal] = mapped_column(MONEY)


class PurchaseOrderEvent(UuidPk, Base):
    """What happened to an order, with a full copy of it when a revision is replaced. Append-only."""

    __tablename__ = "purchase_order_events"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "order_id"], ["purchase_orders.tenant_id", "purchase_orders.id"]),
        Index("ix_purchase_order_events_order", "tenant_id", "order_id", "created_at"),
    )

    tenant_id: Mapped[UUID]
    order_id: Mapped[UUID]
    revision: Mapped[int]
    kind: Mapped[str]
    note: Mapped[str | None]
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    actor_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.clock_timestamp())


class SupplierPayment(UuidPk, Base):
    """Money paid to or returned by a supplier, or a credit note of the supplier, which moves no money but lowers what
    is owed. A mistake is corrected by a reversal, never by an edit."""

    __tablename__ = "supplier_payments"
    __table_args__ = (
        CheckConstraint("kind IN ('deposit', 'balance', 'refund', 'credit', 'reversal')", name="kind"),
        # Refunds are negative; a reversal has the opposite sign of what it reverses.
        CheckConstraint(
            "amount <> 0 AND (kind <> 'refund' OR amount < 0) AND (kind NOT IN ('deposit', 'balance', 'credit') OR amount > 0)",
            name="amount_sign",
        ),
        CheckConstraint("(kind = 'reversal') = (reverses_id IS NOT NULL)", name="reversal"),
        CheckConstraint("exchange_rate > 0", name="rate_positive"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "reverses_id"),
        ForeignKeyConstraint(["tenant_id", "order_id"], ["purchase_orders.tenant_id", "purchase_orders.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "reverses_id"], ["supplier_payments.tenant_id", "supplier_payments.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "money_account_id"], ["accounts.tenant_id", "accounts.id"]),
        Index("ix_supplier_payments_order", "tenant_id", "order_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    order_id: Mapped[UUID]
    kind: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(MONEY)  # In the currency of the order
    # What one unit of that currency cost on the day, in the base currency. A snapshot.
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    base_currency: Mapped[str] = mapped_column(CHAR(3))
    paid_on: Mapped[date]
    reference: Mapped[str]
    note: Mapped[str] = mapped_column(server_default="", default="")
    reverses_id: Mapped[UUID | None]
    money_account_id: Mapped[UUID | None]  # Null: the bank
    recorded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class Receipt(UuidPk, Base):
    """Goods that arrived. The accepted part goes into stock. A wrong receipt is voided and entered again."""

    __tablename__ = "goods_receipts"
    __table_args__ = (
        CheckConstraint("(voided_at IS NULL) = (void_reason IS NULL)", name="void_reason"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "order_id"], ["purchase_orders.tenant_id", "purchase_orders.id"]),
        ForeignKeyConstraint(["tenant_id", "shipment_id"], ["shipments.tenant_id", "shipments.id"]),
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        Index("ix_goods_receipts_order", "tenant_id", "order_id"),
        Index("ix_goods_receipts_shipment", "tenant_id", "shipment_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    order_id: Mapped[UUID]
    shipment_id: Mapped[UUID | None]
    warehouse_id: Mapped[UUID | None]  # Set once the goods are in stock
    received_on: Mapped[date]
    note: Mapped[str] = mapped_column(server_default="", default="")
    over_receipt_reason: Mapped[str | None]
    received_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    voided_at: Mapped[datetime | None] = mapped_column(TZ)
    voided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    void_reason: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class ReceiptItem(UuidPk, Base):
    __tablename__ = "goods_receipt_items"
    __table_args__ = (
        CheckConstraint("received > 0 AND rejected >= 0 AND rejected <= received", name="quantities"),
        CheckConstraint("rejected = 0 OR rejection_reason IS NOT NULL", name="rejection_reason"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "receipt_id", "order_item_id"),
        ForeignKeyConstraint(["tenant_id", "receipt_id"], ["goods_receipts.tenant_id", "goods_receipts.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "order_item_id"], ["purchase_order_items.tenant_id", "purchase_order_items.id"]
        ),
        Index("ix_goods_receipt_items_order_item", "tenant_id", "order_item_id"),
    )

    tenant_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    order_item_id: Mapped[UUID]
    received: Mapped[Decimal] = mapped_column(QUANTITY)  # Base units, as counted
    rejected: Mapped[Decimal] = mapped_column(QUANTITY, server_default=text("0"))
    rejection_reason: Mapped[str | None]
