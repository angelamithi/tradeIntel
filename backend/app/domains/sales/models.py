"""Sales. All amounts are in the base currency; quantities of deliveries, returns and invoices are base units.

Every change of a customer's documents happens under a lock on the customer, see `service.lock_customer`.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk
from app.domains.catalogue.models import QUANTITY

TZ = DateTime(timezone=True)
MONEY = Numeric(18, 2)
PERCENT = Numeric(6, 3)
ZERO = text("0")
VARIANT = (["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"])
CUSTOMER = (["tenant_id", "customer_id"], ["customers.tenant_id", "customers.id"])


class SalesSettings(Timestamps, Base):
    """What is printed on documents, and what a salesperson may do alone."""

    __tablename__ = "sales_settings"
    __table_args__ = (
        CheckConstraint("max_discount_percent BETWEEN 0 AND 100", name="discount"),
        CheckConstraint("quote_days BETWEEN 1 AND 365", name="quote_days"),
        CheckConstraint(
            "invoice_prefix ~ '^[A-Z0-9]{1,8}$' AND credit_prefix ~ '^[A-Z0-9]{1,8}$' "
            "AND invoice_prefix <> credit_prefix",
            name="prefixes",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    legal_name: Mapped[str]
    address: Mapped[str]
    tax_pin: Mapped[str]
    phone: Mapped[str]
    email: Mapped[str]
    payment_details: Mapped[str]
    footer: Mapped[str]
    charges_tax: Mapped[bool]
    default_tax_code: Mapped[str | None]
    max_discount_percent: Mapped[Decimal] = mapped_column(PERCENT)
    quote_days: Mapped[int]
    invoice_prefix: Mapped[str]
    credit_prefix: Mapped[str]
    version: Mapped[int]


class SalesTaxRate(UuidPk, Base):
    """Entered by the organisation with its source. None is supplied."""

    __tablename__ = "sales_tax_rates"
    __table_args__ = (
        CheckConstraint("percent BETWEEN 0 AND 100", name="percent"),
        CheckConstraint("code ~ '^[A-Z0-9]{1,10}$'", name="code"),
        Index("ix_sales_tax_rates_code", "tenant_id", "code", "effective_from"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    code: Mapped[str]
    name: Mapped[str]
    percent: Mapped[Decimal] = mapped_column(PERCENT)
    effective_from: Mapped[date]
    source: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    withdrawn_at: Mapped[datetime | None] = mapped_column(TZ)


class ProductTax(Base):
    __tablename__ = "product_taxes"
    __table_args__ = (ForeignKeyConstraint(*VARIANT),)

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    variant_id: Mapped[UUID] = mapped_column(primary_key=True)
    tax_code: Mapped[str]


class PriceList(UuidPk, Timestamps, Base):
    __tablename__ = "price_lists"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "name"),
        Index("uq_price_lists_default", "tenant_id", unique=True, postgresql_where=text("is_default")),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str]
    includes_tax: Mapped[bool]
    is_default: Mapped[bool]
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)


class Price(UuidPk, Base):
    """Append-only. The newest one that is in force counts; no price takes the product off the list."""

    __tablename__ = "prices"
    __table_args__ = (
        CheckConstraint("price >= 0 AND units_per_pack > 0", name="positive"),
        ForeignKeyConstraint(["tenant_id", "price_list_id"], ["price_lists.tenant_id", "price_lists.id"]),
        ForeignKeyConstraint(*VARIANT),
        Index("ix_prices_lookup", "tenant_id", "price_list_id", "variant_id", "unit_code", "effective_from"),
    )

    tenant_id: Mapped[UUID]
    price_list_id: Mapped[UUID]
    variant_id: Mapped[UUID]
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    units_per_pack: Mapped[Decimal] = mapped_column(QUANTITY)
    price: Mapped[Decimal | None] = mapped_column(QUANTITY)
    effective_from: Mapped[date]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.clock_timestamp())


class CustomerTerms(Timestamps, Base):
    """How one customer buys. Without a row: default price list, no credit."""

    __tablename__ = "customer_terms"
    __table_args__ = (
        CheckConstraint("payment_days BETWEEN 0 AND 365 AND credit_limit >= 0", name="terms"),
        ForeignKeyConstraint(*CUSTOMER),
        ForeignKeyConstraint(["tenant_id", "price_list_id"], ["price_lists.tenant_id", "price_lists.id"]),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    customer_id: Mapped[UUID] = mapped_column(primary_key=True)
    billing_name: Mapped[str]
    tax_pin: Mapped[str]
    billing_address: Mapped[str]
    price_list_id: Mapped[UUID | None]
    payment_days: Mapped[int]
    credit_limit: Mapped[Decimal] = mapped_column(MONEY)
    on_hold: Mapped[bool]
    version: Mapped[int]


class _Line:
    """Shared by quotations and orders."""

    position: Mapped[int]
    variant_id: Mapped[UUID]
    unit_code: Mapped[str] = mapped_column(ForeignKey("units.code"))
    units_per_pack: Mapped[Decimal] = mapped_column(QUANTITY)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    unit_price: Mapped[Decimal] = mapped_column(QUANTITY)
    list_price: Mapped[Decimal | None] = mapped_column(QUANTITY)  # When the line was written
    discount_percent: Mapped[Decimal] = mapped_column(PERCENT)
    # As on the day the line was written. An invoice uses the rate of its own day.
    tax_code: Mapped[str | None]
    tax_percent: Mapped[Decimal] = mapped_column(PERCENT)


LINE = "quantity > 0 AND units_per_pack > 0 AND unit_price >= 0 AND discount_percent BETWEEN 0 AND 100"


class Quotation(UuidPk, Base):
    __tablename__ = "quotations"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'sent', 'ordered', 'declined', 'cancelled')", name="status"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(*CUSTOMER),
        Index("ix_quotations_page", "tenant_id", "created_at", "id"),
        Index("ix_quotations_customer", "tenant_id", "customer_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    customer_id: Mapped[UUID]
    status: Mapped[str]
    includes_tax: Mapped[bool]
    valid_until: Mapped[date]
    note: Mapped[str]
    close_reason: Mapped[str | None]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    version: Mapped[int]


class QuotationItem(UuidPk, _Line, Base):
    __tablename__ = "quotation_items"
    __table_args__ = (
        CheckConstraint(LINE, name="line"),
        ForeignKeyConstraint(["tenant_id", "quotation_id"], ["quotations.tenant_id", "quotations.id"]),
        ForeignKeyConstraint(*VARIANT),
        Index("ix_quotation_items_quotation", "tenant_id", "quotation_id"),
    )

    tenant_id: Mapped[UUID]
    quotation_id: Mapped[UUID]


class SalesOrder(UuidPk, Base):
    """`completed`: nothing is left to deliver or to invoice."""

    __tablename__ = "sales_orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'submitted', 'confirmed', 'completed', 'cancelled')", name="status"
        ),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(*CUSTOMER),
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        ForeignKeyConstraint(["tenant_id", "quotation_id"], ["quotations.tenant_id", "quotations.id"]),
        Index("ix_sales_orders_page", "tenant_id", "created_at", "id"),
        Index("ix_sales_orders_customer", "tenant_id", "customer_id"),
        Index(
            "ix_sales_orders_open", "tenant_id", "warehouse_id", postgresql_where=text("status = 'confirmed'")
        ),
        Index("ix_sales_orders_quotation", "tenant_id", "quotation_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    quotation_id: Mapped[UUID | None]
    customer_id: Mapped[UUID]
    warehouse_id: Mapped[UUID]
    status: Mapped[str]
    includes_tax: Mapped[bool]
    payment_days: Mapped[int]
    customer_reference: Mapped[str]
    deliver_to: Mapped[str]
    note: Mapped[str]
    reasons: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]", default=list)
    # True once somebody or the credit limit allowed delivery before payment.
    credit_released: Mapped[bool] = mapped_column(server_default="false", default=False)
    # True once the rest will not be delivered.
    closed_short: Mapped[bool] = mapped_column(server_default="false", default=False)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    changed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decision_note: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    confirmed_at: Mapped[datetime | None] = mapped_column(TZ)
    version: Mapped[int]


class SalesOrderItem(UuidPk, _Line, Base):
    __tablename__ = "sales_order_items"
    __table_args__ = (
        CheckConstraint(LINE, name="line"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "order_id"], ["sales_orders.tenant_id", "sales_orders.id"]),
        ForeignKeyConstraint(*VARIANT),
        Index("ix_sales_order_items_order", "tenant_id", "order_id"),
    )

    tenant_id: Mapped[UUID]
    order_id: Mapped[UUID]


BALANCE = (
    ["tenant_id", "batch_id", "bin_id"],
    ["stock_balances.tenant_id", "stock_balances.batch_id", "stock_balances.bin_id"],
)


class Allocation(Base):
    """Goods reserved for an order line that nobody picks yet. Counted in `stock_balances.reserved`."""

    __tablename__ = "sales_allocations"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity"),
        ForeignKeyConstraint(
            ["tenant_id", "order_item_id"], ["sales_order_items.tenant_id", "sales_order_items.id"]
        ),
        ForeignKeyConstraint(*BALANCE),
        Index("ix_sales_allocations_balance", "tenant_id", "batch_id", "bin_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    order_item_id: Mapped[UUID] = mapped_column(primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(primary_key=True)
    bin_id: Mapped[UUID] = mapped_column(primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)


class Delivery(UuidPk, Base):
    """Its goods stay reserved until it is dispatched. Then they leave the stock."""

    __tablename__ = "deliveries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('picking', 'packed', 'dispatched', 'delivered', 'cancelled')", name="status"
        ),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "order_id"], ["sales_orders.tenant_id", "sales_orders.id"]),
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        Index("ix_deliveries_page", "tenant_id", "created_at", "id"),
        Index("ix_deliveries_order", "tenant_id", "order_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    order_id: Mapped[UUID]
    warehouse_id: Mapped[UUID]
    status: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    packed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    dispatched_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    dispatched_at: Mapped[datetime | None] = mapped_column(TZ)
    carrier: Mapped[str | None]
    delivered_on: Mapped[date | None]
    # Who signed for it. Personal data, removed by the retention job.
    received_by_name: Mapped[str | None]
    delivery_note: Mapped[str | None]
    cancel_reason: Mapped[str | None]


class DeliveryItem(UuidPk, Base):
    __tablename__ = "delivery_items"
    __table_args__ = (
        CheckConstraint("quantity > 0 AND returned BETWEEN 0 AND quantity", name="quantity"),
        CheckConstraint("cost >= returned_cost AND returned_cost >= 0", name="cost"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "delivery_id"], ["deliveries.tenant_id", "deliveries.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "order_item_id"], ["sales_order_items.tenant_id", "sales_order_items.id"]
        ),
        ForeignKeyConstraint(*BALANCE),
        Index("ix_delivery_items_delivery", "tenant_id", "delivery_id"),
        Index("ix_delivery_items_order_item", "tenant_id", "order_item_id"),
        Index("ix_delivery_items_balance", "tenant_id", "batch_id", "bin_id"),
    )

    tenant_id: Mapped[UUID]
    delivery_id: Mapped[UUID]
    order_item_id: Mapped[UUID]
    batch_id: Mapped[UUID]
    bin_id: Mapped[UUID]
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    cost: Mapped[Decimal] = mapped_column(MONEY, server_default=ZERO, default=Decimal(0))  # Set at dispatch
    returned: Mapped[Decimal] = mapped_column(QUANTITY, server_default=ZERO, default=Decimal(0))
    returned_cost: Mapped[Decimal] = mapped_column(MONEY, server_default=ZERO, default=Decimal(0))


class SalesReturn(UuidPk, Base):
    __tablename__ = "sales_returns"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "delivery_id"], ["deliveries.tenant_id", "deliveries.id"]),
        Index("ix_sales_returns_page", "tenant_id", "created_at", "id"),
        Index("ix_sales_returns_delivery", "tenant_id", "delivery_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    delivery_id: Mapped[UUID]
    reason: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class SalesReturnItem(UuidPk, Base):
    """`uninvoiced` units were never billed, so they need no credit note. `uninvoiced_cost` is the cost that no invoice
    will show. It can differ from `cost` when deliveries of the same line had different costs."""

    __tablename__ = "sales_return_items"
    __table_args__ = (
        CheckConstraint("quantity > 0 AND uninvoiced BETWEEN 0 AND quantity", name="quantity"),
        CheckConstraint("uninvoiced_cost >= 0 AND cost >= 0", name="cost"),
        ForeignKeyConstraint(["tenant_id", "return_id"], ["sales_returns.tenant_id", "sales_returns.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "delivery_item_id"], ["delivery_items.tenant_id", "delivery_items.id"]
        ),
        Index("ix_sales_return_items_return", "tenant_id", "return_id"),
        Index("ix_sales_return_items_delivery_item", "tenant_id", "delivery_item_id"),
    )

    tenant_id: Mapped[UUID]
    return_id: Mapped[UUID]
    delivery_item_id: Mapped[UUID]
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    uninvoiced: Mapped[Decimal] = mapped_column(QUANTITY)
    cost: Mapped[Decimal] = mapped_column(MONEY)
    uninvoiced_cost: Mapped[Decimal] = mapped_column(MONEY)


class Invoice(UuidPk, Base):
    """Never changed after it was issued, except for what was paid and credited, and the number of the tax authority."""

    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint("total = net + tax AND net >= 0 AND tax >= 0", name="total"),
        CheckConstraint("paid >= 0 AND credited >= 0 AND paid + credited <= total", name="settled"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "order_id"], ["sales_orders.tenant_id", "sales_orders.id"]),
        ForeignKeyConstraint(*CUSTOMER),
        Index("ix_invoices_page", "tenant_id", "created_at", "id"),
        Index("ix_invoices_customer", "tenant_id", "customer_id", "issued_on"),
        Index("ix_invoices_order", "tenant_id", "order_id"),
        Index("ix_invoices_issued", "tenant_id", "issued_on"),
        Index("ix_invoices_open", "tenant_id", "due_on", postgresql_where=text("paid + credited < total")),
        Index("uq_invoices_fiscal", "tenant_id", "fiscal_reference", unique=True),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    order_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    issued_on: Mapped[date]
    due_on: Mapped[date]
    currency: Mapped[str]
    seller: Mapped[dict[str, Any]] = mapped_column(JSONB)
    buyer: Mapped[dict[str, Any]] = mapped_column(JSONB)
    includes_tax: Mapped[bool]
    net: Mapped[Decimal] = mapped_column(MONEY)
    tax: Mapped[Decimal] = mapped_column(MONEY)
    total: Mapped[Decimal] = mapped_column(MONEY)
    paid: Mapped[Decimal] = mapped_column(MONEY, server_default=ZERO, default=Decimal(0))
    credited: Mapped[Decimal] = mapped_column(MONEY, server_default=ZERO, default=Decimal(0))
    fiscal_reference: Mapped[str | None]  # Given by the tax authority, typed in. KRA eTIMS in Kenya
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class InvoiceItem(UuidPk, Base):
    __tablename__ = "invoice_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "invoice_id"], ["invoices.tenant_id", "invoices.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "order_item_id"], ["sales_order_items.tenant_id", "sales_order_items.id"]
        ),
        ForeignKeyConstraint(*VARIANT),
        Index("ix_invoice_items_invoice", "tenant_id", "invoice_id"),
        Index("ix_invoice_items_order_item", "tenant_id", "order_item_id"),
    )

    tenant_id: Mapped[UUID]
    invoice_id: Mapped[UUID]
    order_item_id: Mapped[UUID]
    position: Mapped[int]
    variant_id: Mapped[UUID]
    description: Mapped[str]
    unit_code: Mapped[str]
    units_per_pack: Mapped[Decimal] = mapped_column(QUANTITY)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    unit_price: Mapped[Decimal] = mapped_column(QUANTITY)
    discount_percent: Mapped[Decimal] = mapped_column(PERCENT)
    tax_code: Mapped[str | None]
    tax_percent: Mapped[Decimal] = mapped_column(PERCENT)
    net: Mapped[Decimal] = mapped_column(MONEY)
    tax: Mapped[Decimal] = mapped_column(MONEY)
    cost: Mapped[Decimal] = mapped_column(MONEY)  # What the goods cost. Never shown with the invoice


class CreditNote(UuidPk, Base):
    """Gets its number when somebody else approved it, so the numbers have no gaps."""

    __tablename__ = "credit_notes"
    __table_args__ = (
        CheckConstraint("status IN ('submitted', 'issued', 'rejected')", name="status"),
        CheckConstraint("(number IS NOT NULL) = (status = 'issued')", name="number"),
        CheckConstraint("total = net + tax AND total > 0", name="total"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "invoice_id"], ["invoices.tenant_id", "invoices.id"]),
        ForeignKeyConstraint(*CUSTOMER),
        Index("ix_credit_notes_page", "tenant_id", "created_at", "id"),
        Index("ix_credit_notes_invoice", "tenant_id", "invoice_id"),
        Index("ix_credit_notes_customer", "tenant_id", "customer_id"),
        Index("uq_credit_notes_fiscal", "tenant_id", "fiscal_reference", unique=True),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str | None]
    invoice_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    status: Mapped[str]
    reason: Mapped[str]
    net: Mapped[Decimal] = mapped_column(MONEY)
    tax: Mapped[Decimal] = mapped_column(MONEY)
    total: Mapped[Decimal] = mapped_column(MONEY)
    issued_on: Mapped[date | None]
    fiscal_reference: Mapped[str | None]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decision_note: Mapped[str | None]


class CreditNoteItem(UuidPk, Base):
    """`quantity` is zero for a price reduction."""

    __tablename__ = "credit_note_items"
    __table_args__ = (
        CheckConstraint("quantity >= 0 AND net >= 0 AND tax >= 0", name="positive"),
        ForeignKeyConstraint(["tenant_id", "credit_note_id"], ["credit_notes.tenant_id", "credit_notes.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "invoice_item_id"], ["invoice_items.tenant_id", "invoice_items.id"]
        ),
        Index("ix_credit_note_items_note", "tenant_id", "credit_note_id"),
        Index("ix_credit_note_items_invoice_item", "tenant_id", "invoice_item_id"),
    )

    tenant_id: Mapped[UUID]
    credit_note_id: Mapped[UUID]
    invoice_item_id: Mapped[UUID]
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    net: Mapped[Decimal] = mapped_column(MONEY)
    tax: Mapped[Decimal] = mapped_column(MONEY)


class CustomerPayment(UuidPk, Base):
    """Money that arrived. Recording it moves no money. Corrected by a reversal, never changed."""

    __tablename__ = "customer_payments"
    __table_args__ = (
        CheckConstraint("method IN ('cash', 'mpesa', 'bank', 'cheque', 'other')", name="method"),
        CheckConstraint(
            "amount > 0 AND allocated >= 0 AND refunded >= 0 AND allocated + refunded <= amount", name="amount"
        ),
        CheckConstraint("reversed_at IS NULL OR allocated + refunded = 0", name="reversed"),
        CheckConstraint("method = 'cash' OR reference <> ''", name="reference"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(*CUSTOMER),
        ForeignKeyConstraint(["tenant_id", "money_account_id"], ["accounts.tenant_id", "accounts.id"]),
        Index("ix_customer_payments_page", "tenant_id", "created_at", "id"),
        Index("ix_customer_payments_customer", "tenant_id", "customer_id"),
        # The same M-Pesa code or bank reference is the same money.
        Index(
            "uq_customer_payments_reference", "tenant_id", "method", text("upper(reference)"), unique=True,
            postgresql_where=text("reversed_at IS NULL AND reference <> ''"),
        ),
    )  # fmt: skip

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    customer_id: Mapped[UUID]
    amount: Mapped[Decimal] = mapped_column(MONEY)
    allocated: Mapped[Decimal] = mapped_column(MONEY, server_default=ZERO, default=Decimal(0))
    refunded: Mapped[Decimal] = mapped_column(MONEY, server_default=ZERO, default=Decimal(0))
    method: Mapped[str]
    money_account_id: Mapped[UUID | None]  # Null: the account of the method
    reference: Mapped[str]
    received_on: Mapped[date]
    note: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    reversed_at: Mapped[datetime | None] = mapped_column(TZ)
    reversed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    reversal_reason: Mapped[str | None]


class PaymentAllocation(UuidPk, Base):
    """Which invoice a payment settles. Ended when the payment is reversed or a credit note made it too much."""

    __tablename__ = "payment_allocations"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount"),
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"], ["customer_payments.tenant_id", "customer_payments.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "invoice_id"], ["invoices.tenant_id", "invoices.id"]),
        Index("ix_payment_allocations_payment", "tenant_id", "payment_id"),
        Index("ix_payment_allocations_invoice", "tenant_id", "invoice_id"),
    )

    tenant_id: Mapped[UUID]
    payment_id: Mapped[UUID]
    invoice_id: Mapped[UUID]
    amount: Mapped[Decimal] = mapped_column(MONEY)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.clock_timestamp())
    ended_at: Mapped[datetime | None] = mapped_column(TZ)
