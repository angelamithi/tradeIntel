"""Quotations and sales orders.

An order without anything unusual is confirmed at once. Otherwise somebody else has to approve it, see
`reasons`.
A confirmed order gets all goods that are free; the rest is a backorder.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import Conflict, NotFound, PermissionDenied, Unprocessable
from app.domains.catalogue.models import Variant
from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.inventory import service as inventory
from app.domains.inventory.ledger import Ledger
from app.domains.inventory.models import Bin, StockBatch
from app.domains.purchasing.service import next_number
from app.domains.sales import settings
from app.domains.sales.common import (
    ZERO,
    ensure,
    lock_order,
    now,
    order_items,
    progress,
    record,
    same_version,
    settle,
    usable_customer,
    value_of,
)
from app.domains.sales.models import (
    Allocation,
    CustomerPayment,
    Delivery,
    Invoice,
    PriceList,
    Quotation,
    QuotationItem,
    SalesOrder,
    SalesOrderItem,
)
from app.domains.sales.pricing import HUNDRED
from app.domains.sales.schemas import (
    ConvertIn,
    LineIn,
    QuotationIn,
    QuotationPut,
    SalesOrderIn,
    SalesOrderPut,
)
from app.domains.sourcing.service import today
from app.security.authz import TenantContext

CREDIT_REASONS = {"on_hold", "overdue", "credit_limit"}


# --- Lines ----------------------------------------------------------------------------------------------


def _lines(
    ctx: TenantContext, items: Sequence[LineIn], price_list: PriceList | None, includes_tax: bool
) -> list[dict[str, Any]]:
    day, ids = today(ctx), {i.variant_id for i in items}
    variants = {
        v.id: v
        for v in ctx.db.execute(
            select(Variant).where(Variant.tenant_id == ctx.tenant_id, Variant.id.in_(ids))
        ).scalars()
    }
    if ids - variants.keys():
        raise NotFound("Product not found", code="variant_not_found")
    usable = price_list and price_list.includes_tax == includes_tax
    listed = settings.prices(ctx, price_list.id, day, ids) if price_list and usable else {}
    taxes = settings.taxes(ctx, ids, day)
    out = []
    for position, item in enumerate(items):
        variant = variants[item.variant_id]
        if not variant.is_active:
            raise Conflict(f"{variant.sku} is no longer sold", code="product_inactive")
        price = listed.get((item.variant_id, item.unit_code))
        size = settings.pack_size(
            ctx, variant, item.unit_code, item.units_per_pack or (price.units_per_pack if price else None)
        )
        on_list = price.price if price and price.units_per_pack == size else None
        if item.unit_price is None and on_list is None:
            raise Unprocessable(
                f"{variant.sku} has no price per {item.unit_code} on the list", code="price_missing",
                extra={"variant_id": str(variant.id)},
            )  # fmt: skip
        code, percent = taxes[item.variant_id]
        out.append({
            "id": uuid4(), "tenant_id": ctx.tenant_id, "position": position, "variant_id": variant.id,
            "unit_code": item.unit_code, "units_per_pack": size, "quantity": item.quantity,
            "unit_price": on_list if item.unit_price is None else item.unit_price, "list_price": on_list,
            "discount_percent": item.discount_percent, "tax_code": code, "tax_percent": percent,
        })  # fmt: skip
    return out


def price_reasons(ctx: TenantContext, items: Sequence[QuotationItem | SalesOrderItem]) -> list[str]:
    allowed = settings.get_settings(ctx).max_discount_percent
    found = set()
    for i in items:
        if i.list_price is None:
            found.add("price")
        elif i.unit_price * (HUNDRED - i.discount_percent) < i.list_price * (HUNDRED - allowed):
            found.add("discount")
    return sorted(found)


# --- Quotations -----------------------------------------------------------------------------------------


def lock_quotation(ctx: TenantContext, quotation_id: UUID) -> Quotation:
    row = ctx.db.execute(
        select(Quotation)
        .join(Customer, (Customer.tenant_id == Quotation.tenant_id) & (Customer.id == Quotation.customer_id))
        .where(Quotation.tenant_id == ctx.tenant_id, Quotation.id == quotation_id, customers.visible(ctx))
        .with_for_update(of=Quotation)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Quotation not found", code="quotation_not_found")
    return row


def quotation_items(ctx: TenantContext, quotation_id: UUID) -> list[QuotationItem]:
    return list(
        ctx.db.execute(
            select(QuotationItem)
            .where(QuotationItem.tenant_id == ctx.tenant_id, QuotationItem.quotation_id == quotation_id)
            .order_by(QuotationItem.position)
        ).scalars()
    )


def create_quotation(ctx: TenantContext, body: QuotationIn) -> UUID:
    customer = usable_customer(ctx, body.customer_id)
    until = body.valid_until or today(ctx) + timedelta(days=settings.get_settings(ctx).quote_days)
    if until < today(ctx):
        raise Unprocessable("The date is in the past", code="past_date")
    price_list = settings.list_for(ctx, customer.id)
    includes = bool(price_list and price_list.includes_tax)
    lines = _lines(ctx, body.items, price_list, includes)
    row = Quotation(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        number=next_number(ctx, "QUO"),
        customer_id=customer.id,
        status="draft",
        includes_tax=includes,
        valid_until=until,
        note=body.note,
        created_by=ctx.user_id,
        version=1,
    )
    ctx.db.add(row)
    ctx.db.flush()
    ctx.db.add_all(QuotationItem(quotation_id=row.id, **x) for x in lines)
    ctx.db.flush()
    record(ctx, "quotation.created", "quotation", row.id, {"number": row.number, "lines": len(lines)})
    return row.id


def update_quotation(ctx: TenantContext, quotation_id: UUID, body: QuotationPut) -> None:
    row = lock_quotation(ctx, quotation_id)
    ensure(row, "draft")
    same_version(row, body.version)
    if body.valid_until < today(ctx):
        raise Unprocessable("The date is in the past", code="past_date")
    lines = _lines(ctx, body.items, settings.list_for(ctx, row.customer_id), row.includes_tax)
    ctx.db.execute(
        delete(QuotationItem).where(
            QuotationItem.tenant_id == ctx.tenant_id, QuotationItem.quotation_id == row.id
        )
    )
    ctx.db.add_all(QuotationItem(quotation_id=row.id, **x) for x in lines)
    row.valid_until, row.note, row.version = body.valid_until, body.note, row.version + 1
    ctx.db.flush()
    record(ctx, "quotation.updated", "quotation", row.id, {"number": row.number, "lines": len(lines)})


def send_quotation(ctx: TenantContext, quotation_id: UUID, version: int) -> None:
    """Marks it as given to the customer. From then on its lines are fixed."""
    row = lock_quotation(ctx, quotation_id)
    ensure(row, "draft")
    same_version(row, version)
    if row.valid_until < today(ctx):
        raise Conflict("The quotation has expired", code="quotation_expired")
    found = price_reasons(ctx, quotation_items(ctx, row.id))
    if found and not ctx.grants.has("sale:approve"):
        raise Conflict(
            "This price needs somebody who approves orders",
            code="price_needs_approval",
            extra={"reasons": found},
        )
    row.status, row.version = "sent", row.version + 1
    ctx.db.flush()
    record(ctx, "quotation.sent", "quotation", row.id, {"number": row.number})


def close_quotation(ctx: TenantContext, quotation_id: UUID, reason: str, *, declined: bool) -> None:
    row = lock_quotation(ctx, quotation_id)
    if declined:
        ensure(row, "sent")
    else:
        ensure(row, "draft", "sent")
    row.status = "declined" if declined else "cancelled"
    row.close_reason, row.version = reason, row.version + 1
    ctx.db.flush()
    record(ctx, f"quotation.{row.status}", "quotation", row.id, {"number": row.number}, reason)


def convert_quotation(ctx: TenantContext, quotation_id: UUID, body: ConvertIn) -> UUID:
    row = lock_quotation(ctx, quotation_id)
    ensure(row, "sent")
    if row.valid_until < today(ctx):
        raise Conflict("The quotation has expired", code="quotation_expired")
    usable_customer(ctx, row.customer_id)
    fixed = ("position", "variant_id", "unit_code", "units_per_pack", "quantity", "unit_price", "list_price",
             "discount_percent", "tax_code", "tax_percent")  # fmt: skip
    lines = [
        {"id": uuid4(), "tenant_id": ctx.tenant_id, **{k: getattr(i, k) for k in fixed}}
        for i in quotation_items(ctx, row.id)
    ]
    row.status, row.version = "ordered", row.version + 1
    return _insert_order(
        ctx, row.customer_id, row.includes_tax, lines, quotation_id=row.id, note=row.note, **body.model_dump()
    )


# --- Orders ---------------------------------------------------------------------------------------------


def _insert_order(
    ctx: TenantContext, customer_id: UUID, includes_tax: bool, lines: list[dict[str, Any]], *,
    warehouse_id: UUID, **values: Any,
) -> UUID:  # fmt: skip
    inventory.get_warehouse(ctx, warehouse_id)
    order = SalesOrder(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        number=next_number(ctx, "SO"),
        customer_id=customer_id,
        warehouse_id=warehouse_id,
        status="draft",
        includes_tax=includes_tax,
        created_by=ctx.user_id,
        changed_by=ctx.user_id,
        payment_days=settings.get_terms(ctx, customer_id).payment_days,
        version=1,
        **values,
    )
    ctx.db.add(order)
    ctx.db.flush()
    ctx.db.add_all(SalesOrderItem(order_id=order.id, **x) for x in lines)
    ctx.db.flush()
    record(ctx, "sales_order.created", "sales_order", order.id, {"number": order.number, "lines": len(lines)})
    return order.id


def create_order(ctx: TenantContext, body: SalesOrderIn) -> UUID:
    customer = usable_customer(ctx, body.customer_id)
    price_list = settings.list_for(ctx, customer.id)
    includes = bool(price_list and price_list.includes_tax)
    lines = _lines(ctx, body.items, price_list, includes)
    return _insert_order(
        ctx, customer.id, includes, lines, **body.model_dump(exclude={"customer_id", "items"})
    )


def update_order(ctx: TenantContext, order_id: UUID, body: SalesOrderPut) -> None:
    _, order = lock_order(ctx, order_id)
    ensure(order, "draft")
    same_version(order, body.version)
    inventory.get_warehouse(ctx, body.warehouse_id)
    lines = _lines(ctx, body.items, settings.list_for(ctx, order.customer_id), order.includes_tax)
    ctx.db.execute(
        delete(SalesOrderItem).where(
            SalesOrderItem.tenant_id == ctx.tenant_id, SalesOrderItem.order_id == order.id
        )
    )
    ctx.db.add_all(SalesOrderItem(order_id=order.id, **x) for x in lines)
    for name in ("warehouse_id", "customer_reference", "deliver_to", "note"):
        setattr(order, name, getattr(body, name))
    order.changed_by, order.version = ctx.user_id, order.version + 1
    ctx.db.flush()
    record(ctx, "sales_order.updated", "sales_order", order.id, {"number": order.number, "lines": len(lines)})


@dataclass(frozen=True)
class Position:
    """What a customer owes or will owe, with tax."""

    limit: Decimal
    on_hold: bool
    open_invoices: Decimal
    overdue: Decimal
    unallocated: Decimal
    uninvoiced: Decimal
    undelivered: Decimal

    @property
    def owed(self) -> Decimal:
        """Without goods that are still here."""
        return self.open_invoices - self.unallocated + self.uninvoiced


def position(ctx: TenantContext, customer_id: UUID) -> Position:
    t, terms = ctx.tenant_id, settings.get_terms(ctx, customer_id)
    left = Invoice.total - Invoice.paid - Invoice.credited
    open_, overdue = ctx.db.execute(
        select(
            func.coalesce(func.sum(left), 0),
            func.coalesce(func.sum(left).filter(Invoice.due_on < today(ctx)), 0),
        ).where(Invoice.tenant_id == t, Invoice.customer_id == customer_id, left > 0)
    ).one()
    unallocated = ctx.db.execute(
        select(
            func.coalesce(
                func.sum(CustomerPayment.amount - CustomerPayment.allocated - CustomerPayment.refunded), 0
            )
        ).where(
            CustomerPayment.tenant_id == t,
            CustomerPayment.customer_id == customer_id,
            CustomerPayment.reversed_at.is_(None),
        )
    ).scalar_one()
    orders = {
        o.id: o
        for o in ctx.db.execute(
            select(SalesOrder).where(
                SalesOrder.tenant_id == t,
                SalesOrder.customer_id == customer_id,
                SalesOrder.status == "confirmed",
            )
        ).scalars()
    }
    items = order_items(ctx, list(orders))
    done = progress(ctx, list(orders.values()), items)
    uninvoiced = undelivered = ZERO
    for i in items:
        uninvoiced += value_of(orders[i.order_id], i, done[i.id].to_invoice).total
        undelivered += value_of(orders[i.order_id], i, done[i.id].undelivered).total
    return Position(terms.credit_limit, terms.on_hold, open_, overdue, unallocated, uninvoiced, undelivered)


def order_total(order: SalesOrder, items: Sequence[SalesOrderItem]) -> Decimal:
    return sum((value_of(order, i, i.quantity * i.units_per_pack).total for i in items), ZERO)


def reasons(ctx: TenantContext, order: SalesOrder) -> tuple[list[str], bool]:
    """Why somebody has to approve this order, and whether it may leave before it is paid.

    A customer without payment days pays first, so a limit that is passed needs no approval: the goods
    wait for the
    money, see `deliveries.dispatch`.
    """
    items, p = order_items(ctx, [order.id]), position(ctx, order.customer_id)
    if order.quotation_id is None:  # Prices may have changed since it was written
        price_list = settings.list_for(ctx, order.customer_id)
        listed = {}
        if price_list and price_list.includes_tax == order.includes_tax:
            listed = settings.prices(ctx, price_list.id, today(ctx), {i.variant_id for i in items})
        for i in items:
            price = listed.get((i.variant_id, i.unit_code))
            i.list_price = price.price if price and price.units_per_pack == i.units_per_pack else None
    found = price_reasons(ctx, items)
    within = p.owed + p.undelivered + order_total(order, items) <= p.limit
    if p.on_hold:
        found.append("on_hold")
    if p.overdue > 0:
        found.append("overdue")
    if not within and order.payment_days > 0:
        found.append("credit_limit")
    return found, within


def submit_order(ctx: TenantContext, order_id: UUID, version: int) -> None:
    customer, order = lock_order(ctx, order_id)
    ensure(order, "draft")
    same_version(order, version)
    usable_customer(ctx, customer.id)
    found, within = reasons(ctx, order)
    order.changed_by, order.reasons, order.version = ctx.user_id, found, order.version + 1
    if found:
        order.status = "submitted"
        ctx.db.flush()
        record(
            ctx, "sales_order.submitted", "sales_order", order.id, {"number": order.number, "reasons": found}
        )
    else:
        _confirm(ctx, customer, order, released=within)


def ensure_other_person(ctx: TenantContext, order: SalesOrder) -> None:
    if ctx.user_id in (order.created_by, order.changed_by):
        raise PermissionDenied("Somebody else has to approve this order", code="self_approval")


def approve_order(ctx: TenantContext, order_id: UUID, version: int, note: str) -> None:
    customer, order = lock_order(ctx, order_id)
    ensure(order, "submitted")
    same_version(order, version)
    ensure_other_person(ctx, order)
    found, within = reasons(ctx, order)
    order.reasons, order.decided_by, order.decision_note = found, ctx.user_id, note or None
    order.version += 1
    _confirm(ctx, customer, order, released=within or bool(CREDIT_REASONS & set(found)))


def return_order(ctx: TenantContext, order_id: UUID, reason: str) -> None:
    """Back to a draft: refused by the approver, or taken back by whoever works on it."""
    _, order = lock_order(ctx, order_id)
    ensure(order, "submitted")
    if not ctx.grants.has("sale:approve") and ctx.user_id not in (order.created_by, order.changed_by):
        raise PermissionDenied(permission="sale:approve")
    order.status, order.decided_by, order.decision_note = "draft", ctx.user_id, reason
    order.version += 1
    ctx.db.flush()
    record(ctx, "sales_order.returned", "sales_order", order.id, {"number": order.number}, reason)


def release_order(ctx: TenantContext, order_id: UUID, reason: str) -> None:
    """Let the goods leave although they are not paid."""
    _, order = lock_order(ctx, order_id)
    ensure(order, "confirmed")
    ensure_other_person(ctx, order)
    hold = settings.get_terms(ctx, order.customer_id).on_hold
    if order.credit_released and (not hold or "on_hold" in order.reasons):
        raise Conflict("This order may already be delivered", code="invalid_transition")
    order.credit_released = True
    if hold:
        order.reasons = sorted({*order.reasons, "on_hold"})
    order.decided_by, order.decision_note, order.version = ctx.user_id, reason, order.version + 1
    ctx.db.flush()
    record(ctx, "sales_order.released", "sales_order", order.id, {"number": order.number}, reason)


def _confirm(ctx: TenantContext, customer: Customer, order: SalesOrder, *, released: bool) -> None:
    order.status, order.confirmed_at, order.credit_released = "confirmed", now(), released
    customer.last_activity_at = now()
    if customer.status == "prospect":
        customer.status = "active"
        customer.version += 1
    ctx.db.flush()
    record(
        ctx,
        "sales_order.confirmed",
        "sales_order",
        order.id,
        {"number": order.number, "reasons": order.reasons},
    )
    allocate(ctx, order)


# --- Reserving ------------------------------------------------------------------------------------------


def lock_stock(ctx: TenantContext, order: SalesOrder, items: Sequence[SalesOrderItem]) -> Ledger:
    return Ledger(
        ctx, {i.variant_id for i in items}, kind="reserve", reference=("sales_order", order.id, order.number)
    )


def keep(ctx: TenantContext, order_item_id: UUID, batch_id: UUID, bin_id: UUID, quantity: Decimal) -> None:
    stmt = insert(Allocation).values(
        tenant_id=ctx.tenant_id,
        order_item_id=order_item_id,
        batch_id=batch_id,
        bin_id=bin_id,
        quantity=quantity,
    )
    ctx.db.execute(
        stmt.on_conflict_do_update(
            index_elements=["tenant_id", "order_item_id", "batch_id", "bin_id"],
            set_={"quantity": Allocation.quantity + stmt.excluded.quantity},
        )
    )


def _give_back(ctx: TenantContext, item_ids: Sequence[UUID], *, unusable_only: bool = False) -> None:
    stmt = select(Allocation).where(
        Allocation.tenant_id == ctx.tenant_id, Allocation.order_item_id.in_(item_ids)
    )
    if unusable_only:
        stmt = (
            stmt.join(
                StockBatch,
                (StockBatch.tenant_id == Allocation.tenant_id) & (StockBatch.id == Allocation.batch_id),
            )
            .join(Bin, (Bin.tenant_id == Allocation.tenant_id) & (Bin.id == Allocation.bin_id))
            .where(or_(StockBatch.expires_on < today(ctx), Bin.is_hold))
        )
    for a in ctx.db.execute(stmt.execution_options(populate_existing=True)).scalars().all():
        inventory.unhold(ctx, a.batch_id, a.bin_id, a.quantity)
        ctx.db.delete(a)
    ctx.db.flush()


def allocate(ctx: TenantContext, order: SalesOrder) -> None:
    """Reserve what is missing, as far as it is there. Call with the order locked."""
    if order.closed_short:
        return
    items = order_items(ctx, [order.id])
    lock_stock(ctx, order, items)
    _give_back(ctx, [i.id for i in items], unusable_only=True)
    done = progress(ctx, [order], items)
    for i in items:
        if (missing := done[i.id].missing) > 0:
            for batch_id, bin_id, quantity in inventory.hold(ctx, order.warehouse_id, i.variant_id, missing):
                keep(ctx, i.id, batch_id, bin_id, quantity)


def allocate_order(ctx: TenantContext, order_id: UUID) -> None:
    _, order = lock_order(ctx, order_id)
    ensure(order, "confirmed")
    allocate(ctx, order)
    record(ctx, "sales_order.reserved", "sales_order", order.id, {"number": order.number})


# --- Ending ---------------------------------------------------------------------------------------------


def _ensure_nothing_open(ctx: TenantContext, order: SalesOrder) -> None:
    busy = select(Delivery.id).where(
        Delivery.tenant_id == ctx.tenant_id,
        Delivery.order_id == order.id,
        Delivery.status.in_(("picking", "packed")),
    )
    if ctx.db.execute(busy.limit(1)).first():
        raise Conflict(
            "The warehouse is picking this order. Cancel that delivery first", code="delivery_open"
        )


def cancel_order(ctx: TenantContext, order_id: UUID, reason: str) -> None:
    _, order = lock_order(ctx, order_id)
    ensure(order, "draft", "submitted", "confirmed")
    _ensure_nothing_open(ctx, order)
    items = order_items(ctx, [order.id])
    if any(p.delivered for p in progress(ctx, [order], items).values()):
        raise Conflict("Some goods have left. Close the rest instead", code="already_delivered")
    lock_stock(ctx, order, items)
    _give_back(ctx, [i.id for i in items])
    order.status, order.decision_note, order.version = "cancelled", reason, order.version + 1
    ctx.db.flush()
    record(ctx, "sales_order.cancelled", "sales_order", order.id, {"number": order.number}, reason)


def close_order(ctx: TenantContext, order_id: UUID, reason: str) -> None:
    """Do not deliver the rest."""
    _, order = lock_order(ctx, order_id)
    ensure(order, "confirmed")
    if order.closed_short:
        raise Conflict("The rest was already closed", code="invalid_transition")
    _ensure_nothing_open(ctx, order)
    items = order_items(ctx, [order.id])
    if not any(p.delivered for p in progress(ctx, [order], items).values()):
        raise Conflict("Nothing has left yet. Cancel the order instead", code="nothing_delivered")
    lock_stock(ctx, order, items)
    _give_back(ctx, [i.id for i in items])
    order.closed_short, order.decision_note, order.version = True, reason, order.version + 1
    ctx.db.flush()
    record(ctx, "sales_order.closed", "sales_order", order.id, {"number": order.number}, reason)
    settle(ctx, order)
