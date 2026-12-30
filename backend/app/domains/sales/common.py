"""What the parts of sales share: locks, names and how far each order line is.

Lock order: customer, order, delivery or invoice, number series, then `Ledger`. Everything that changes
the account
or an order of a customer locks that customer first, so limits and what is left to do cannot be passed twice.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from app.core.errors import Conflict, NotFound
from app.domains.audit import service as audit
from app.domains.catalogue.models import Product, Variant
from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.sales import pricing
from app.domains.sales.models import (
    Allocation,
    CreditNote,
    CreditNoteItem,
    Delivery,
    DeliveryItem,
    InvoiceItem,
    SalesOrder,
    SalesOrderItem,
    SalesReturnItem,
)
from app.security.authz import TenantContext

ZERO = Decimal(0)


def now() -> datetime:
    return datetime.now(UTC)


def record(
    ctx: TenantContext, action: str, kind: str, id_: UUID, changes: dict[str, Any], reason: str | None = None
) -> None:
    """No costs or margins: whoever reads the trail may not be allowed to see them."""
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, action, target=(kind, id_), changes=changes, reason=reason or None
    )


def lock_customer(ctx: TenantContext, customer_id: UUID) -> Customer:
    """Does not check who may see the customer. The caller did, or works in the warehouse."""
    return ctx.db.execute(
        select(Customer)
        .where(Customer.tenant_id == ctx.tenant_id, Customer.id == customer_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).scalar_one()


def usable_customer(ctx: TenantContext, customer_id: UUID) -> Customer:
    customer = customers.get_customer(ctx, customer_id)
    if customer.status == "archived":
        raise Conflict("This customer is archived", code="customer_archived")
    return customer


def lock_order(ctx: TenantContext, order_id: UUID, *, seen: bool = True) -> tuple[Customer, SalesOrder]:
    """`seen`: only orders of customers this person may see."""
    stmt = (
        select(SalesOrder.customer_id)
        .join(
            Customer, (Customer.tenant_id == SalesOrder.tenant_id) & (Customer.id == SalesOrder.customer_id)
        )
        .where(SalesOrder.tenant_id == ctx.tenant_id, SalesOrder.id == order_id)
    )
    customer_id = ctx.db.execute(stmt.where(customers.visible(ctx)) if seen else stmt).scalar_one_or_none()
    if customer_id is None:
        raise NotFound("Order not found", code="sales_order_not_found")
    customer = lock_customer(ctx, customer_id)
    order = ctx.db.execute(
        select(SalesOrder)
        .where(SalesOrder.tenant_id == ctx.tenant_id, SalesOrder.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    return customer, order


def ensure(row: Any, *status: str) -> None:
    if row.status not in status:
        raise Conflict(f"Not possible while this is {row.status}", code="invalid_transition")


def same_version(row: Any, version: int) -> None:
    if row.version != version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")


def names(ctx: TenantContext, variant_ids: Iterable[UUID]) -> dict[UUID, tuple[str, str, str]]:
    """Name, base unit and SKU."""
    rows = ctx.db.execute(
        select(Variant.id, Product.name, Variant.name, Variant.base_unit_code, Variant.sku)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(Variant.tenant_id == ctx.tenant_id, Variant.id.in_(set(variant_ids)))
    )
    return {i: (f"{product}, {name}", unit, sku) for i, product, name, unit, sku in rows}


def order_items(ctx: TenantContext, order_ids: Collection[UUID]) -> list[SalesOrderItem]:
    return list(
        ctx.db.execute(
            select(SalesOrderItem)
            .where(SalesOrderItem.tenant_id == ctx.tenant_id, SalesOrderItem.order_id.in_(order_ids))
            .order_by(SalesOrderItem.order_id, SalesOrderItem.position)
        ).scalars()
    )


@dataclass
class Progress:
    """Base units of one order line."""

    ordered: Decimal
    closed: bool = False  # The rest will not be delivered
    reserved: Decimal = ZERO
    picking: Decimal = ZERO
    delivered: Decimal = ZERO
    invoiced: Decimal = ZERO
    returned: Decimal = ZERO
    returned_uninvoiced: Decimal = ZERO
    credited: Decimal = ZERO  # Also what waits for approval
    cost_left: Decimal = ZERO  # Of delivered goods that are not invoiced

    @property
    def undelivered(self) -> Decimal:
        return ZERO if self.closed else self.ordered - self.delivered

    @property
    def missing(self) -> Decimal:
        return ZERO if self.closed else self.ordered - self.delivered - self.picking - self.reserved

    @property
    def to_invoice(self) -> Decimal:
        return self.delivered - self.invoiced - self.returned_uninvoiced

    @property
    def to_credit(self) -> Decimal:
        return max(self.returned - self.returned_uninvoiced - self.credited, ZERO)


def progress(
    ctx: TenantContext, orders: Collection[SalesOrder], items: Collection[SalesOrderItem]
) -> dict[UUID, Progress]:
    t, ids = ctx.tenant_id, [i.id for i in items]
    closed = {o.id: o.closed_short or o.status == "cancelled" for o in orders}
    out = {i.id: Progress(i.quantity * i.units_per_pack, closed[i.order_id]) for i in items}
    total = func.sum
    for id_, q in ctx.db.execute(
        select(Allocation.order_item_id, total(Allocation.quantity))
        .where(Allocation.tenant_id == t, Allocation.order_item_id.in_(ids))
        .group_by(Allocation.order_item_id)
    ):
        out[id_].reserved = q
    for id_, status, q, cost in ctx.db.execute(
        select(
            DeliveryItem.order_item_id,
            Delivery.status,
            total(DeliveryItem.quantity),
            total(DeliveryItem.cost),
        )
        .join(
            Delivery,
            (Delivery.tenant_id == DeliveryItem.tenant_id) & (Delivery.id == DeliveryItem.delivery_id),
        )
        .where(
            DeliveryItem.tenant_id == t, DeliveryItem.order_item_id.in_(ids), Delivery.status != "cancelled"
        )
        .group_by(DeliveryItem.order_item_id, Delivery.status)
    ):
        if status in ("picking", "packed"):
            out[id_].picking += q
        else:
            out[id_].delivered += q
            out[id_].cost_left += cost
    for id_, q, cost in ctx.db.execute(
        select(InvoiceItem.order_item_id, total(InvoiceItem.quantity), total(InvoiceItem.cost))
        .where(InvoiceItem.tenant_id == t, InvoiceItem.order_item_id.in_(ids))
        .group_by(InvoiceItem.order_item_id)
    ):
        out[id_].invoiced = q
        out[id_].cost_left -= cost
    for id_, q, free, cost in ctx.db.execute(
        select(
            DeliveryItem.order_item_id, total(SalesReturnItem.quantity), total(SalesReturnItem.uninvoiced),
            total(SalesReturnItem.uninvoiced_cost),
        )
        .join(
            DeliveryItem,
            (DeliveryItem.tenant_id == SalesReturnItem.tenant_id)
            & (DeliveryItem.id == SalesReturnItem.delivery_item_id),
        )
        .where(SalesReturnItem.tenant_id == t, DeliveryItem.order_item_id.in_(ids))
        .group_by(DeliveryItem.order_item_id)
    ):  # fmt: skip
        out[id_].returned, out[id_].returned_uninvoiced = q, free
        out[id_].cost_left -= cost
    for id_, q in ctx.db.execute(
        select(InvoiceItem.order_item_id, total(CreditNoteItem.quantity))
        .join(
            InvoiceItem,
            (InvoiceItem.tenant_id == CreditNoteItem.tenant_id)
            & (InvoiceItem.id == CreditNoteItem.invoice_item_id),
        )
        .join(
            CreditNote,
            (CreditNote.tenant_id == CreditNoteItem.tenant_id)
            & (CreditNote.id == CreditNoteItem.credit_note_id),
        )
        .where(
            CreditNoteItem.tenant_id == t, InvoiceItem.order_item_id.in_(ids), CreditNote.status != "rejected"
        )
        .group_by(InvoiceItem.order_item_id)
    ):
        out[id_].credited = q
    return out


def value_of(order: SalesOrder, item: SalesOrderItem, units: Decimal) -> pricing.Amount:
    return pricing.line(
        units / item.units_per_pack,
        item.unit_price,
        item.discount_percent,
        item.tax_percent,
        includes_tax=order.includes_tax,
    )


def settle(ctx: TenantContext, order: SalesOrder) -> None:
    """Completed as soon as nothing is left to deliver or to invoice."""
    ctx.db.flush()
    if order.status != "confirmed":
        return
    done = progress(ctx, [order], order_items(ctx, [order.id])).values()
    if not any(p.undelivered or p.to_invoice for p in done):
        order.status = "completed"
        order.version += 1
        ctx.db.flush()
