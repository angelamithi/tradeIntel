"""Picking, packing, dispatch, proof of delivery and goods that come back.

Nobody here needs to see prices. Goods leave the stock at dispatch, through the ledger.
"""

from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, and_, false, or_, select

from app.core.errors import Conflict, NotFound, Unprocessable
from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.inventory import service as inventory
from app.domains.inventory.ledger import Ledger
from app.domains.inventory.models import Bin, StockBatch, Warehouse
from app.domains.inventory.receiving import bin_of
from app.domains.purchasing.service import next_number
from app.domains.sales.common import (
    ZERO,
    ensure,
    lock_order,
    now,
    order_items,
    progress,
    record,
    settle,
    value_of,
)
from app.domains.sales.models import (
    Allocation,
    Delivery,
    DeliveryItem,
    SalesOrder,
    SalesReturn,
    SalesReturnItem,
)
from app.domains.sales.orders import allocate, keep, position
from app.domains.sales.pricing import money
from app.domains.sales.schemas import DeliveredIn, DeliveryIn, DispatchIn, ReturnIn
from app.domains.sourcing.service import today
from app.security.authz import TenantContext


def visible(ctx: TenantContext) -> ColumnElement[bool]:
    """On Delivery joined with SalesOrder and Customer: the own warehouses, or the own customers."""
    allowed: list[ColumnElement[bool]] = [false()]
    if ctx.grants.has_somewhere("delivery:manage"):
        allowed.append(Delivery.warehouse_id.in_(inventory.warehouse_ids(ctx, "delivery:manage")))
    if ctx.grants.has("sale:read"):
        allowed.append(customers.visible(ctx))
    return and_(Delivery.tenant_id == ctx.tenant_id, or_(*allowed))


def get_delivery(ctx: TenantContext, delivery_id: UUID, *, manage: bool = False) -> Delivery:
    row = ctx.db.execute(
        select(Delivery)
        .join(SalesOrder, (SalesOrder.tenant_id == Delivery.tenant_id) & (SalesOrder.id == Delivery.order_id))
        .join(
            Customer, (Customer.tenant_id == SalesOrder.tenant_id) & (Customer.id == SalesOrder.customer_id)
        )
        .where(visible(ctx), Delivery.id == delivery_id)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Delivery not found", code="delivery_not_found")
    if manage:
        ctx.check("delivery:manage", branch_of(ctx, row.warehouse_id))
    return row


def branch_of(ctx: TenantContext, warehouse_id: UUID) -> UUID | None:
    return ctx.db.execute(
        select(Warehouse.branch_id).where(Warehouse.tenant_id == ctx.tenant_id, Warehouse.id == warehouse_id)
    ).scalar_one()


def _lock(ctx: TenantContext, delivery_id: UUID) -> tuple[SalesOrder, Delivery]:
    order_id = get_delivery(ctx, delivery_id, manage=True).order_id
    _, order = lock_order(ctx, order_id, seen=False)
    delivery = ctx.db.execute(
        select(Delivery)
        .where(Delivery.tenant_id == ctx.tenant_id, Delivery.id == delivery_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    return order, delivery


def items_of(ctx: TenantContext, delivery_id: UUID) -> list[DeliveryItem]:
    return list(
        ctx.db.execute(
            select(DeliveryItem)
            .where(DeliveryItem.tenant_id == ctx.tenant_id, DeliveryItem.delivery_id == delivery_id)
            .order_by(DeliveryItem.order_item_id, DeliveryItem.batch_id, DeliveryItem.bin_id)
            .execution_options(populate_existing=True)
        ).scalars()
    )


def create_delivery(ctx: TenantContext, body: DeliveryIn) -> UUID:
    """Take reserved goods into picking. They stay reserved until they leave."""
    warehouse_id = ctx.db.execute(
        select(SalesOrder.warehouse_id).where(
            SalesOrder.tenant_id == ctx.tenant_id,
            SalesOrder.id == body.order_id,
            SalesOrder.warehouse_id.in_(inventory.warehouse_ids(ctx, "delivery:manage")),
        )
    ).scalar_one_or_none()
    if warehouse_id is None:
        raise NotFound("Order not found", code="sales_order_not_found")
    _, order = lock_order(ctx, body.order_id, seen=False)
    ensure(order, "confirmed")
    number = next_number(ctx, "DN")
    allocate(ctx, order)
    items = order_items(ctx, [order.id])
    done = progress(ctx, [order], items)
    wanted = {i.id: done[i.id].reserved for i in items}
    if body.items is not None:
        asked = {p.order_item_id: p.quantity for p in body.items}
        if asked.keys() - wanted.keys():
            raise NotFound("Order line not found", code="order_line_not_found")
        for id_, quantity in asked.items():
            if quantity > wanted[id_]:
                raise Conflict(
                    f"Only {wanted[id_].normalize():f} are reserved for this line", code="not_enough_stock",
                    extra={"available": str(wanted[id_])},
                )  # fmt: skip
        wanted = asked
    if not any(wanted.values()):
        raise Conflict("No goods are reserved for this order", code="nothing_to_deliver")
    delivery = Delivery(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        number=number,
        order_id=order.id,
        warehouse_id=order.warehouse_id,
        status="picking",
        created_by=ctx.user_id,
    )
    ctx.db.add(delivery)
    ctx.db.flush()
    rows = ctx.db.execute(
        select(Allocation, StockBatch.expires_on)
        .join(
            StockBatch,
            (StockBatch.tenant_id == Allocation.tenant_id) & (StockBatch.id == Allocation.batch_id),
        )
        .where(Allocation.tenant_id == ctx.tenant_id, Allocation.order_item_id.in_(wanted))
        .order_by(
            StockBatch.expires_on.nulls_last(), StockBatch.received_on, StockBatch.id, Allocation.bin_id
        )
        .execution_options(populate_existing=True)
    ).all()
    for a, _ in rows:
        take = min(wanted[a.order_item_id], a.quantity)
        if not take:
            continue
        wanted[a.order_item_id] -= take
        ctx.db.add(
            DeliveryItem(
                id=uuid4(), tenant_id=ctx.tenant_id, delivery_id=delivery.id, order_item_id=a.order_item_id,
                batch_id=a.batch_id, bin_id=a.bin_id, quantity=take,
            )
        )  # fmt: skip
        if take == a.quantity:
            ctx.db.delete(a)
        else:
            a.quantity -= take
    ctx.db.flush()
    record(ctx, "delivery.created", "delivery", delivery.id, {"number": number, "order": order.number})
    return delivery.id


def pack(ctx: TenantContext, delivery_id: UUID) -> None:
    _, delivery = _lock(ctx, delivery_id)
    ensure(delivery, "picking")
    delivery.status, delivery.packed_by = "packed", ctx.user_id
    ctx.db.flush()
    record(ctx, "delivery.packed", "delivery", delivery.id, {"number": delivery.number})


def cancel(ctx: TenantContext, delivery_id: UUID, reason: str) -> None:
    """The goods go back to the shelf and stay reserved for the order."""
    order, delivery = _lock(ctx, delivery_id)
    ensure(delivery, "picking", "packed")
    delivery.status, delivery.cancel_reason = "cancelled", reason
    ctx.db.flush()
    for i in items_of(ctx, delivery.id):
        keep(ctx, i.order_item_id, i.batch_id, i.bin_id, i.quantity)
    record(
        ctx,
        "delivery.cancelled",
        "delivery",
        delivery.id,
        {"number": delivery.number, "order": order.number},
        reason,
    )


def _ensure_paid(ctx: TenantContext, order: SalesOrder, items: list[DeliveryItem]) -> None:
    """The message shows no amounts: the warehouse may not see them."""
    p = position(ctx, order.customer_id)
    if p.on_hold and "on_hold" not in order.reasons:
        raise Conflict("Deliveries to this customer are stopped", code="customer_on_hold")
    if order.credit_released:
        return
    lines = {i.id: i for i in order_items(ctx, [order.id])}
    value = ZERO
    for id_ in {i.order_item_id for i in items}:
        quantity = sum((i.quantity for i in items if i.order_item_id == id_), ZERO)
        value += value_of(order, lines[id_], quantity).total
    if p.owed + value > p.limit:
        raise Conflict("This order has to be paid before it leaves", code="payment_missing")


def dispatch(ctx: TenantContext, delivery_id: UUID, body: DispatchIn) -> None:
    order, delivery = _lock(ctx, delivery_id)
    ensure(delivery, "packed")
    items = items_of(ctx, delivery.id)
    _ensure_paid(ctx, order, items)
    variants = {i.id: i.variant_id for i in order_items(ctx, [order.id])}
    ledger = Ledger(
        ctx,
        {variants[i.order_item_id] for i in items},
        kind="sale",
        reference=("delivery", delivery.id, delivery.number),
    )
    bins = _bins(ctx, {i.bin_id for i in items})
    for i in items:
        batch = ledger.batch(i.batch_id)
        if batch.expires_on and batch.expires_on < today(ctx):
            raise Conflict(f"Batch {batch.number} has expired. Pick again", code="batch_expired")
        ledger.balance(batch, bins[i.bin_id]).reserved -= i.quantity
        ctx.db.flush()
        i.cost = ledger.issue(batch, bins[i.bin_id], i.quantity)
    delivery.status, delivery.dispatched_by, delivery.dispatched_at = "dispatched", ctx.user_id, now()
    delivery.carrier = body.carrier or None
    ctx.db.flush()
    record(
        ctx,
        "delivery.dispatched",
        "delivery",
        delivery.id,
        {"number": delivery.number, "order": order.number},
    )


def _bins(ctx: TenantContext, ids: set[UUID]) -> dict[UUID, Bin]:
    rows = ctx.db.execute(select(Bin).where(Bin.tenant_id == ctx.tenant_id, Bin.id.in_(ids))).scalars()
    return {b.id: b for b in rows}


def mark_delivered(ctx: TenantContext, delivery_id: UUID, body: DeliveredIn) -> None:
    _, delivery = _lock(ctx, delivery_id)
    ensure(delivery, "dispatched")
    assert delivery.dispatched_at is not None  # noqa: S101  # nosec B101
    if body.delivered_on > today(ctx):
        raise Unprocessable("The date is in the future", code="future_date")
    if body.delivered_on < delivery.dispatched_at.astimezone(ZoneInfo(ctx.tenant.timezone)).date():
        raise Unprocessable("The goods left later than that", code="before_dispatch")
    delivery.status, delivery.delivered_on = "delivered", body.delivered_on
    delivery.received_by_name, delivery.delivery_note = body.received_by_name or None, body.note or None
    ctx.db.flush()
    # The trail says that somebody signed, not who.
    record(
        ctx, "delivery.delivered", "delivery", delivery.id,
        {"number": delivery.number, "signed": bool(body.received_by_name)},
    )  # fmt: skip


def take_back(ctx: TenantContext, delivery_id: UUID, body: ReturnIn) -> UUID:
    """Goods come back into the hold bin, at the cost they left with. Checked goods are moved to a shelf
    from there.

    What was not invoiced yet simply is not invoiced. For the rest a credit note is needed.
    """
    order, delivery = _lock(ctx, delivery_id)
    ensure(delivery, "dispatched", "delivered")
    items = {i.id: i for i in items_of(ctx, delivery.id)}
    if {p.delivery_item_id for p in body.items} - items.keys():
        raise NotFound("Delivery line not found", code="delivery_line_not_found")
    lines = order_items(ctx, [order.id])
    variants, done = {i.id: i.variant_id for i in lines}, progress(ctx, [order], lines)
    hold = bin_of(ctx, delivery.warehouse_id, hold=True)
    row = SalesReturn(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "RET"), delivery_id=delivery.id,
        reason=body.reason, created_by=ctx.user_id,
    )  # fmt: skip
    ledger = Ledger(
        ctx,
        {variants[items[p.delivery_item_id].order_item_id] for p in body.items},
        kind="customer_return",
        reference=("sales_return", row.id, row.number),
        note=body.reason,
    )
    ctx.db.add(row)
    ctx.db.flush()
    for part in body.items:
        item = items[part.delivery_item_id]
        left = item.quantity - item.returned
        if part.quantity > left:
            raise Conflict(
                f"Only {left.normalize():f} of this line are with the customer", code="too_many_returned",
                extra={"available": str(left)},
            )  # fmt: skip
        cost_left = item.cost - item.returned_cost
        cost = cost_left if part.quantity == left else money(cost_left * part.quantity / left)
        p = done[item.order_item_id]
        free = min(part.quantity, p.to_invoice)
        # Of the cost that no invoice took over, the share of these units. All of it goes with the last
        # ones, even
        # if they left with another delivery at another cost, so that no cost is lost.
        free_cost = p.cost_left if free == p.to_invoice else money(p.cost_left * free / p.to_invoice)
        p.returned_uninvoiced, p.cost_left = p.returned_uninvoiced + free, p.cost_left - free_cost
        ledger.take_back(ledger.batch(item.batch_id), hold, part.quantity, cost)
        item.returned, item.returned_cost = item.returned + part.quantity, item.returned_cost + cost
        ctx.db.add(
            SalesReturnItem(
                id=uuid4(), tenant_id=ctx.tenant_id, return_id=row.id, delivery_item_id=item.id,
                quantity=part.quantity, uninvoiced=free, cost=cost, uninvoiced_cost=free_cost,
            )
        )  # fmt: skip
        ctx.db.flush()
    record(
        ctx,
        "sales_return.recorded",
        "sales_return",
        row.id,
        {"number": row.number, "delivery": delivery.number},
    )
    settle(ctx, order)
    return row.id
