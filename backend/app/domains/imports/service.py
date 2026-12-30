"""Shipments, their costs, and landed cost with approval. Lock order: shipment first, then orders by ID."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select, update

from app.core.errors import Conflict, NotFound, PermissionDenied, Unprocessable
from app.domains.accounting.models import Disbursement
from app.domains.audit import service as audit
from app.domains.catalogue import service as catalogue
from app.domains.catalogue.models import Product, Variant
from app.domains.imports import costing
from app.domains.imports.models import (
    ChargeRate,
    CostComponent,
    LandedCost,
    LandedCostLine,
    Shipment,
    ShipmentEvent,
    ShipmentItem,
)
from app.domains.imports.schemas import (
    ChargeEstimate,
    CostIn,
    Costing,
    CostingCharge,
    CostingLine,
    EstimatedCharge,
    EventIn,
    GoodsRatesIn,
    RateIn,
    Reconciliation,
    ShipmentIn,
    ShipmentItemsPut,
    ShipmentPatch,
    SubmitCostingIn,
)
from app.domains.inventory import receiving
from app.domains.purchasing import service as purchasing
from app.domains.purchasing.models import PurchaseOrder, PurchaseOrderItem, Receipt, ReceiptItem
from app.domains.sourcing.service import today
from app.domains.tenancy.service import apply_changes
from app.security.authz import TenantContext

ZERO = Decimal(0)


def _now() -> datetime:
    return datetime.now(UTC)


def _audit(
    ctx: TenantContext, action: str, shipment: Shipment, changes: dict[str, Any], reason: str | None = None
) -> None:
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, action, target=("shipment", shipment.id), reason=reason or None,
        changes={"number": shipment.number, **changes},
    )  # fmt: skip


def get_shipment(ctx: TenantContext, shipment_id: UUID, *, lock: bool = False) -> Shipment:
    stmt = select(Shipment).where(Shipment.tenant_id == ctx.tenant_id, Shipment.id == shipment_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = ctx.db.execute(stmt).scalar_one_or_none()
    if row is None:
        raise NotFound("Shipment not found", code="shipment_not_found")
    return row


def _open(ctx: TenantContext, shipment_id: UUID, version: int | None = None) -> Shipment:
    row = get_shipment(ctx, shipment_id, lock=True)
    if row.status in ("closed", "cancelled"):
        raise Conflict(f"This shipment is {row.status}", code="invalid_transition")
    if version is not None and row.version != version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    return row


def create_shipment(ctx: TenantContext, body: ShipmentIn) -> UUID:
    row = Shipment(
        id=uuid4(), tenant_id=ctx.tenant_id, number=purchasing.next_number(ctx, "SHP"), status="planned",
        customs_status="none", version=1, created_by=ctx.user_id, **body.model_dump(),
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    _audit(ctx, "shipment.created", row, {"mode": row.mode})
    return row.id


def update_shipment(ctx: TenantContext, shipment_id: UUID, body: ShipmentPatch) -> None:
    row = _open(ctx, shipment_id, body.version)
    diff = apply_changes(row, body.model_dump(exclude_unset=True, exclude={"version"}))
    if row.expected_departure and row.expected_arrival and row.expected_arrival < row.expected_departure:
        raise Unprocessable("The shipment cannot arrive before it leaves", code="dates_out_of_order")
    row.version += 1
    ctx.db.flush()
    _audit(ctx, "shipment.updated", row, {"fields": sorted(diff)})


def shipment_items(ctx: TenantContext, shipment_ids: Sequence[UUID]) -> list[Any]:
    """Rows of shipment item, order item, order."""
    return list(
        ctx.db.execute(
            select(ShipmentItem, PurchaseOrderItem, PurchaseOrder)
            .join(
                PurchaseOrderItem,
                (PurchaseOrderItem.tenant_id == ShipmentItem.tenant_id)
                & (PurchaseOrderItem.id == ShipmentItem.order_item_id),
            )
            .join(
                PurchaseOrder,
                (PurchaseOrder.tenant_id == PurchaseOrderItem.tenant_id)
                & (PurchaseOrder.id == PurchaseOrderItem.order_id),
            )
            .where(ShipmentItem.tenant_id == ctx.tenant_id, ShipmentItem.shipment_id.in_(shipment_ids))
            .order_by(PurchaseOrder.number, PurchaseOrderItem.position)
            .execution_options(populate_existing=True)
        )
    )


def received(
    ctx: TenantContext, shipment_ids: Sequence[UUID]
) -> dict[tuple[UUID, UUID], tuple[Decimal, Decimal]]:
    """(shipment, order item) to units that arrived and units that were refused."""
    rows = ctx.db.execute(
        select(
            Receipt.shipment_id, ReceiptItem.order_item_id, func.sum(ReceiptItem.received),
            func.sum(ReceiptItem.rejected),
        )
        .join(Receipt, (Receipt.tenant_id == ReceiptItem.tenant_id) & (Receipt.id == ReceiptItem.receipt_id))
        .where(
            ReceiptItem.tenant_id == ctx.tenant_id, Receipt.shipment_id.in_(shipment_ids),
            Receipt.voided_at.is_(None),
        )
        .group_by(Receipt.shipment_id, ReceiptItem.order_item_id)
    )  # fmt: skip
    return {(s, i): (a, r) for s, i, a, r in rows if s is not None}


def set_items(ctx: TenantContext, shipment_id: UUID, body: ShipmentItemsPut) -> None:
    row = _open(ctx, shipment_id, body.version)
    ensure_costing_free(ctx, row)
    if received(ctx, [row.id]):
        raise Conflict("Goods of this shipment were already received", code="goods_received")
    wanted = {i.order_item_id: i for i in body.items}
    lines = {
        i: o
        for i, o in ctx.db.execute(
            select(PurchaseOrderItem.id, PurchaseOrderItem.order_id).where(
                PurchaseOrderItem.tenant_id == ctx.tenant_id, PurchaseOrderItem.id.in_(wanted)
            )
        )
    }
    if len(lines) != len(wanted):
        raise NotFound("Order line not found", code="order_line_not_found")
    existing = {s.order_item_id: s for s, _, _ in shipment_items(ctx, [row.id])}
    for order_id in sorted(set(lines.values())):
        order = purchasing.get_order(ctx, order_id, lock=True)
        if order.status not in purchasing.RECEIVABLE:
            raise Conflict(
                f"Order {order.number} is {order.status}. Only approved, open orders can be shipped",
                code="invalid_transition",
            )
    ordered = {
        i.id: purchasing.ordered_units(i) for i in purchasing.order_items(ctx, sorted(set(lines.values())))
    }
    moved = purchasing.movements(ctx, list(wanted))
    for id_, item in wanted.items():
        here = existing[id_].quantity if id_ in existing else ZERO
        if moved[id_].bound - here + item.quantity > ordered[id_]:
            raise Conflict(
                "More would be shipped than is still open on the order",
                code="more_than_ordered",
                extra={"order_item_id": str(id_), "open": str(ordered[id_] - moved[id_].bound + here)},
            )
        values = item.model_dump(exclude={"order_item_id"})
        if id_ in existing:
            for name, value in values.items():
                setattr(existing[id_], name, value)
        else:
            ctx.db.add(
                ShipmentItem(
                    id=uuid4(), tenant_id=ctx.tenant_id, shipment_id=row.id, order_item_id=id_, **values
                )
            )
    gone = [s.id for i, s in existing.items() if i not in wanted]
    if gone:
        in_costing = select(LandedCostLine.id).where(
            LandedCostLine.tenant_id == ctx.tenant_id, LandedCostLine.shipment_item_id.in_(gone)
        )
        if ctx.db.execute(in_costing.limit(1)).first():
            raise Conflict("A line that is part of a landed cost cannot be removed", code="line_in_use")
        ctx.db.execute(
            delete(ShipmentItem).where(ShipmentItem.tenant_id == ctx.tenant_id, ShipmentItem.id.in_(gone))
        )
    row.version += 1
    ctx.db.flush()
    _audit(ctx, "shipment.items_changed", row, {"lines": len(wanted)})


# --- Milestones -----------------------------------------------------------------------------------------

_STATE = {
    "departed": "in_transit",
    "arrived": "arrived",
    "customs_released": "cleared",
    "delivered": "delivered",
}
_RANK = ("planned", "in_transit", "arrived", "cleared", "delivered")
_CUSTOMS = {"customs_entry": "entered", "customs_query": "queried", "customs_released": "released"}


def refresh(ctx: TenantContext, row: Shipment) -> None:
    """Work out status and dates again from the milestones that count."""
    events = list(
        ctx.db.execute(
            select(ShipmentEvent)
            .where(
                ShipmentEvent.tenant_id == ctx.tenant_id,
                ShipmentEvent.shipment_id == row.id,
                ShipmentEvent.voided_at.is_(None),
            )
            .order_by(ShipmentEvent.occurred_on, ShipmentEvent.created_at)
        ).scalars()
    )

    def last(kind: str) -> date | None:
        return next((e.occurred_on for e in reversed(events) if e.kind == kind), None)

    row.departed_on, row.arrived_on, row.delivered_on = last("departed"), last("arrived"), last("delivered")
    dates = [d for d in (row.departed_on, row.arrived_on, row.delivered_on) if d]
    if dates != sorted(dates):
        raise Unprocessable("These dates are out of order", code="dates_out_of_order")
    reached = [_STATE[e.kind] for e in events if e.kind in _STATE]
    row.status = max(reached, key=_RANK.index, default="planned")
    row.customs_status = next((_CUSTOMS[e.kind] for e in reversed(events) if e.kind in _CUSTOMS), "none")
    if not row.costing_open:
        row.status = "closed"
    ctx.db.flush()


def add_event(ctx: TenantContext, shipment_id: UUID, body: EventIn) -> None:
    row = _open(ctx, shipment_id)
    if body.occurred_on > today(ctx):
        raise Unprocessable("A milestone cannot be in the future", code="future_date")
    if body.kind in _STATE and not shipment_items(ctx, [row.id]):
        raise Conflict("Add the goods of this shipment first", code="shipment_empty")
    ctx.db.add(
        ShipmentEvent(
            id=uuid4(),
            tenant_id=ctx.tenant_id,
            shipment_id=row.id,
            recorded_by=ctx.user_id,
            **body.model_dump(),
        )
    )
    ctx.db.flush()
    refresh(ctx, row)
    _audit(ctx, "shipment.milestone", row, {"kind": body.kind, "date": body.occurred_on.isoformat()})


def void_event(ctx: TenantContext, shipment_id: UUID, event_id: UUID, reason: str) -> None:
    row = _open(ctx, shipment_id)
    event = ctx.db.execute(
        select(ShipmentEvent).where(
            ShipmentEvent.tenant_id == ctx.tenant_id,
            ShipmentEvent.id == event_id,
            ShipmentEvent.shipment_id == shipment_id,
        )
    ).scalar_one_or_none()
    if event is None:
        raise NotFound("Milestone not found")
    if event.voided_at:
        raise Conflict("This milestone is already voided", code="invalid_transition")
    event.voided_at, event.void_reason = _now(), reason
    ctx.db.flush()
    refresh(ctx, row)
    if row.status == "planned" and received(ctx, [row.id]):
        raise Conflict("Goods of this shipment were already received", code="goods_received")
    _audit(ctx, "shipment.milestone_voided", row, {"kind": event.kind}, reason)


def cancel_shipment(ctx: TenantContext, shipment_id: UUID, reason: str) -> None:
    row = _open(ctx, shipment_id)
    ensure_costing_free(ctx, row)
    if received(ctx, [row.id]):
        raise Conflict("Goods of this shipment were already received", code="goods_received")
    row.status = "cancelled"
    row.version += 1
    ctx.db.flush()
    _audit(ctx, "shipment.cancelled", row, {}, reason)


# --- Costs ----------------------------------------------------------------------------------------------


def ensure_costing_free(ctx: TenantContext, row: Shipment) -> None:
    waiting = select(LandedCost.id).where(
        LandedCost.tenant_id == ctx.tenant_id,
        LandedCost.shipment_id == row.id,
        LandedCost.status == "submitted",
    )
    if not row.costing_open or ctx.db.execute(waiting).first():
        raise Conflict(
            "The landed cost of this shipment is submitted or approved. Reopen it first",
            code="landed_cost_exists",
        )


def _rate(ctx: TenantContext, currency: str, given: Decimal | None, day: date) -> Decimal:
    base = ctx.tenant.base_currency
    if currency == base:
        return Decimal(1)
    rate = given or catalogue.rate_on(ctx.db, ctx.tenant_id, currency, base, day)
    if rate is None:
        raise Unprocessable(
            f"Enter what one {currency} cost on that day in {base}", code="exchange_rate_required"
        )
    return rate


def add_cost(ctx: TenantContext, shipment_id: UUID, body: CostIn) -> UUID:
    row = _open(ctx, shipment_id)
    ensure_costing_free(ctx, row)
    if body.stage == "actual" and body.incurred_on > today(ctx):
        raise Unprocessable("A real cost cannot be dated in the future", code="future_date")
    orders = {o.id: o for _, _, o in shipment_items(ctx, [row.id])}
    if body.order_id and body.order_id not in orders:
        raise NotFound("This order has no goods in the shipment", code="order_not_found")
    affected = [orders[body.order_id]] if body.order_id else list(orders.values())
    included = [o for o in affected if body.kind in costing.INCLUDED[o.incoterm]]
    if included and not body.outside_terms_note:
        listed = ", ".join(f"{o.number} ({o.incoterm})" for o in included)
        raise Conflict(
            f"The price of {listed} already includes this. Choose another order, or say why it is charged on top",
            code="included_in_price",
            extra={"orders": [str(o.id) for o in included]},
        )
    if body.replaces_id:
        estimate = ctx.db.execute(
            select(CostComponent).where(
                CostComponent.tenant_id == ctx.tenant_id,
                CostComponent.id == body.replaces_id,
                CostComponent.shipment_id == row.id,
                CostComponent.voided_at.is_(None),
            )
        ).scalar_one_or_none()
        if estimate is None:
            raise NotFound("Estimate not found", code="estimate_not_found")
        if estimate.stage != "estimate" or estimate.kind != body.kind:
            raise Unprocessable("This is not an estimate of the same kind", code="wrong_estimate")
    rate = _rate(ctx, body.currency, body.exchange_rate, body.incurred_on)
    cost = CostComponent(
        id=uuid4(), tenant_id=ctx.tenant_id, shipment_id=row.id, created_by=ctx.user_id, exchange_rate=rate,
        base_amount=costing.money(body.amount * rate), **{
            **body.model_dump(exclude={"exchange_rate"}),
            "outside_terms_note": body.outside_terms_note if included else None,
        },
    )  # fmt: skip
    ctx.db.add(cost)
    ctx.db.flush()
    _audit(ctx, "shipment.cost_added", row, {"kind": body.kind, "stage": body.stage})
    return cost.id


def void_cost(ctx: TenantContext, shipment_id: UUID, cost_id: UUID, reason: str) -> None:
    row = _open(ctx, shipment_id)
    ensure_costing_free(ctx, row)
    cost = ctx.db.execute(
        select(CostComponent).where(
            CostComponent.tenant_id == ctx.tenant_id,
            CostComponent.id == cost_id,
            CostComponent.shipment_id == shipment_id,
        )
    ).scalar_one_or_none()
    if cost is None:
        raise NotFound("Cost not found", code="cost_not_found")
    if cost.voided_at:
        raise Conflict("This cost is already voided", code="invalid_transition")
    paid = select(Disbursement.id).where(
        Disbursement.tenant_id == ctx.tenant_id,
        Disbursement.cost_id == cost.id,
        Disbursement.reversed_at.is_(None),
    )
    if ctx.db.execute(paid.limit(1)).first():
        raise Conflict("Reverse the payments of this cost first", code="cost_paid")
    cost.voided_at, cost.void_reason = _now(), reason
    ctx.db.flush()
    _audit(ctx, "shipment.cost_voided", row, {"kind": cost.kind, "stage": cost.stage}, reason)


def set_goods_rates(ctx: TenantContext, shipment_id: UUID, body: GoodsRatesIn) -> None:
    row = _open(ctx, shipment_id, body.version)
    ensure_costing_free(ctx, row)
    row.goods_rates = {k: str(v) for k, v in body.rates.items() if k != ctx.tenant.base_currency}
    row.goods_rates_note = body.note
    row.version += 1
    ctx.db.flush()
    _audit(ctx, "shipment.goods_rates_set", row, {"currencies": sorted(row.goods_rates)}, body.note)


def costs_of(ctx: TenantContext, shipment_id: UUID) -> list[CostComponent]:
    return list(
        ctx.db.execute(
            select(CostComponent)
            .where(CostComponent.tenant_id == ctx.tenant_id, CostComponent.shipment_id == shipment_id)
            .order_by(CostComponent.created_at, CostComponent.id)
        ).scalars()
    )


def settled(costs: Sequence[CostComponent]) -> set[UUID]:
    """Estimates for which the real cost is known."""
    return {c.replaces_id for c in costs if c.replaces_id and c.voided_at is None}


# --- Landed cost ----------------------------------------------------------------------------------------


@dataclass
class _Goods:
    base: dict[UUID, Decimal]  # Shipment item to goods value in base currency
    rates: dict[str, Decimal]
    missing: set[str]


def _goods(ctx: TenantContext, row: Shipment, items: Sequence[Any]) -> _Goods:
    base = ctx.tenant.base_currency
    day = row.arrived_on or today(ctx)
    rates: dict[str, Decimal] = {}
    missing: set[str] = set()
    for currency in {o.currency for _, _, o in items}:
        chosen = row.goods_rates.get(currency)
        rate = Decimal(chosen) if chosen else catalogue.rate_on(ctx.db, ctx.tenant_id, currency, base, day)
        if rate is None:
            missing.add(currency)
        rates[currency] = rate or ZERO
    # A discount on the whole order lowers every line in proportion to its value.
    factor: dict[UUID, Decimal] = {}
    for order in {o.id: o for _, _, o in items}.values():
        gross = sum((i.quantity * i.unit_price for i in purchasing.order_items(ctx, [order.id])), ZERO)
        factor[order.id] = (gross - order.discount) / gross if gross else Decimal(1)
    return _Goods(
        base={
            s.id: costing.money(
                s.quantity / i.units_per_pack * i.unit_price * factor[o.id] * rates[o.currency]
            )
            for s, i, o in items
        },
        rates=rates,
        missing=missing,
    )


def work_out(ctx: TenantContext, row: Shipment, loss_treatment: str) -> Costing:
    items = shipment_items(ctx, [row.id])
    goods = _goods(ctx, row, items)
    arrived = received(ctx, [row.id])
    costs = [c for c in costs_of(ctx, row.id) if c.voided_at is None]
    done = settled(costs)
    counted = [c for c in costs if c.stage == "actual" or c.id not in done]
    charges = [c for c in counted if not c.recoverable]
    blockers = []
    if not items:
        blockers.append("no_goods")
    if row.status not in ("delivered", "closed"):
        blockers.append("not_delivered")
    if goods.missing:
        blockers.append("exchange_rate_missing")
    if any((row.id, i.id) not in arrived for _, i, _ in items):
        blockers.append("not_received")
    if any(c.stage == "estimate" for c in counted):
        blockers.append("estimates_open")
    if any(o.status not in purchasing.PAYABLE for _, _, o in items):
        blockers.append("order_being_changed")

    def accepted(item_id: UUID) -> Decimal | None:
        found = arrived.get((row.id, item_id))
        return None if found is None else found[0] - found[1]

    rows = [
        costing.Item(
            id=s.id, order_id=o.id, goods=goods.base[s.id], shipped=s.quantity, accepted=accepted(i.id),
            weight=s.weight_kg, volume=s.volume_m3,
        )
        for s, i, o in items
    ]  # fmt: skip
    parts = []
    for c in charges:
        parts.append(costing.Charge(c.id, c.base_amount, c.allocation, c.order_id))
    try:
        lines = costing.cost(rows, parts, loss_treatment)
    except costing.CannotAllocate:
        # Show the goods alone, and say why the rest cannot be divided.
        blockers.append("cannot_allocate")
        lines = costing.cost(rows, [], loss_treatment)
    by_id = {line.item.id: line for line in lines}
    previous = _approved_lines(ctx, row.id)
    label = _labels(ctx, [i.variant_id for _, i, _ in items])
    numbers = {o.id: o.number for _, _, o in items}
    out = []
    for s, i, o in items:
        line, old = by_id[s.id], previous.get(s.id)
        out.append(
            CostingLine(
                shipment_item_id=s.id, variant_id=i.variant_id, product=label[i.variant_id][0],
                base_unit_code=label[i.variant_id][1], order_number=o.number, order_currency=o.currency,
                exchange_rate=goods.rates[o.currency], shipped=s.quantity, accepted=line.item.accepted,
                goods=line.item.goods, charges=line.charges, shares=line.shares, total=line.total,
                loss_percent=line.loss_percent, written_off=line.written_off, inventory_value=line.inventory_value,
                unit_cost=line.unit_cost, previous_unit_cost=old.unit_cost if old else None,
                previous_inventory_value=old.inventory_value if old else None,
            )
        )  # fmt: skip
    total_goods = sum((line.item.goods for line in lines), ZERO)
    total_charges = sum((c.base_amount for c in charges), ZERO)
    recoverable = sum((c.base_amount for c in counted if c.recoverable), ZERO)
    return Costing(
        formula_version=costing.FORMULA_VERSION, base_currency=ctx.tenant.base_currency,
        loss_treatment=loss_treatment, is_preliminary=bool(blockers), blockers=blockers,
        needs_loss_note=any(line.loss_percent >= costing.ABNORMAL_LOSS_PERCENT for line in lines),
        goods=total_goods, charges=total_charges, total=total_goods + total_charges,
        written_off=sum((line.written_off for line in lines), ZERO), recoverable=recoverable,
        cash_needed=total_goods + total_charges + recoverable, lines=out,
        components=[
            CostingCharge(
                id=c.id, kind=c.kind, description=c.description, stage=c.stage, amount=c.base_amount,
                allocation=c.allocation, order_number=numbers.get(c.order_id) if c.order_id else None,
            )
            for c in charges
        ],
        reconciliation=_reconcile(costs),
    )  # fmt: skip


def _labels(ctx: TenantContext, ids: Sequence[UUID]) -> dict[UUID, tuple[str, str, str | None]]:
    rows = ctx.db.execute(
        select(Variant.id, Product.name, Variant.name, Variant.base_unit_code, Variant.hs_code)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(Variant.tenant_id == ctx.tenant_id, Variant.id.in_(ids))
    )
    return {i: (f"{product}, {name}", unit, hs) for i, product, name, unit, hs in rows}


def _reconcile(costs: Sequence[CostComponent]) -> list[Reconciliation]:
    kinds = sorted({c.kind for c in costs})
    out = []
    for kind in kinds:
        estimated = sum((c.base_amount for c in costs if c.kind == kind and c.stage == "estimate"), ZERO)
        actual = sum((c.base_amount for c in costs if c.kind == kind and c.stage == "actual"), ZERO)
        out.append(
            Reconciliation(kind=kind, estimated=estimated, actual=actual, difference=actual - estimated)
        )
    return out


def _approved_lines(ctx: TenantContext, shipment_id: UUID) -> dict[UUID, LandedCostLine]:
    rows = ctx.db.execute(
        select(LandedCostLine)
        .join(
            LandedCost,
            (LandedCost.tenant_id == LandedCostLine.tenant_id)
            & (LandedCost.id == LandedCostLine.landed_cost_id),
        )
        .where(
            LandedCostLine.tenant_id == ctx.tenant_id,
            LandedCost.shipment_id == shipment_id,
            LandedCost.status == "approved",
        )
    ).scalars()
    return {r.shipment_item_id: r for r in rows}


def submit_costing(ctx: TenantContext, shipment_id: UUID, body: SubmitCostingIn) -> UUID:
    row = _open(ctx, shipment_id)
    ensure_costing_free(ctx, row)
    # Prices must not change between working out and storing.
    for order_id in sorted({o.id for _, _, o in shipment_items(ctx, [row.id])}):
        purchasing.get_order(ctx, order_id, lock=True)
    result = work_out(ctx, row, body.loss_treatment)
    if result.blockers:
        raise Conflict(
            "This landed cost is not complete yet",
            code="costing_incomplete",
            extra={"blockers": result.blockers},
        )
    if result.total != body.total:
        raise Conflict("The figures changed meanwhile. Look at them again", code="figures_changed")
    if result.needs_loss_note and len(body.note) < 5:
        raise Unprocessable(
            "Goods were lost or refused. Say why, and why the cost is treated this way",
            code="loss_note_required",
        )
    version = ctx.db.execute(
        select(func.coalesce(func.max(LandedCost.version), 0) + 1).where(
            LandedCost.tenant_id == ctx.tenant_id, LandedCost.shipment_id == row.id
        )
    ).scalar_one()
    landed = LandedCost(
        id=uuid4(), tenant_id=ctx.tenant_id, shipment_id=row.id, version=version, status="submitted",
        formula_version=result.formula_version, base_currency=result.base_currency,
        loss_treatment=body.loss_treatment, note=body.note, total=result.total,
        payload={
            **result.model_dump(mode="json"),
            "goods_rates_note": row.goods_rates_note,
            "arrived_on": row.arrived_on.isoformat() if row.arrived_on else None,
        },
        submitted_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(landed)
    ctx.db.flush()
    ctx.db.add_all(
        LandedCostLine(
            tenant_id=ctx.tenant_id, landed_cost_id=landed.id, shipment_item_id=line.shipment_item_id,
            variant_id=line.variant_id, accepted=line.accepted, goods=line.goods, charges=line.charges,
            written_off=line.written_off, inventory_value=line.inventory_value, unit_cost=line.unit_cost,
        )
        for line in result.lines
    )  # fmt: skip
    ctx.db.flush()
    _audit(ctx, "landed_cost.submitted", row, {"version": version}, body.note)
    return landed.id


def decide_costing(ctx: TenantContext, landed_cost_id: UUID, *, approve: bool, note: str) -> None:
    shipment_id = ctx.db.execute(
        select(LandedCost.shipment_id).where(
            LandedCost.tenant_id == ctx.tenant_id, LandedCost.id == landed_cost_id
        )
    ).scalar_one_or_none()
    if shipment_id is None:
        raise NotFound("Landed cost not found", code="landed_cost_not_found")
    row = get_shipment(ctx, shipment_id, lock=True)
    landed = ctx.db.execute(
        select(LandedCost)
        .where(LandedCost.tenant_id == ctx.tenant_id, LandedCost.id == landed_cost_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    if landed.status != "submitted":
        raise Conflict(f"This landed cost is already {landed.status}", code="invalid_transition")
    if landed.submitted_by == ctx.user_id:
        raise PermissionDenied(
            "Someone else has to decide on your landed cost", code="self_approval",
            permission="landed_cost:approve",
        )  # fmt: skip
    if approve:
        ctx.db.execute(
            update(LandedCost)
            .where(
                LandedCost.tenant_id == ctx.tenant_id, LandedCost.shipment_id == row.id,
                LandedCost.status == "approved",
            )
            .values(status="superseded")
        )  # fmt: skip
        row.costing_open = False
        row.version += 1
    landed.status = "approved" if approve else "rejected"
    landed.decided_by, landed.decided_at, landed.decision_note = ctx.user_id, _now(), note or None
    ctx.db.flush()
    refresh(ctx, row)
    if approve:
        receiving.settle(ctx, row.id, row.number)
    _audit(ctx, f"landed_cost.{landed.status}", row, {"version": landed.version}, note)


def reopen_costing(ctx: TenantContext, shipment_id: UUID, reason: str) -> None:
    """Late or wrong costs. The approved figures stay valid until an adjustment is approved."""
    row = get_shipment(ctx, shipment_id, lock=True)
    if row.costing_open:
        raise Conflict("The landed cost is open already", code="invalid_transition")
    row.costing_open = True
    row.version += 1
    ctx.db.flush()
    refresh(ctx, row)
    _audit(ctx, "landed_cost.reopened", row, {}, reason)


# --- Rates ----------------------------------------------------------------------------------------------


def add_charge_rate(ctx: TenantContext, body: RateIn) -> ChargeRate:
    overlap = select(ChargeRate.id).where(
        ChargeRate.tenant_id == ctx.tenant_id,
        ChargeRate.withdrawn_at.is_(None),
        ChargeRate.hs_code.is_not_distinct_from(body.hs_code),
        ChargeRate.kind == body.kind,
        func.lower(ChargeRate.name) == body.name.lower(),
        ChargeRate.effective_from == body.effective_from,
    )
    if ctx.db.execute(overlap).first():
        raise Conflict("This rate exists already for that day. Withdraw it first", code="duplicate_rate")
    row = ChargeRate(id=uuid4(), tenant_id=ctx.tenant_id, created_by=ctx.user_id, **body.model_dump())
    ctx.db.add(row)
    ctx.db.flush()
    ctx.db.refresh(row)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "charge_rate.added", target=("charge_rate", row.id),
        changes=body.model_dump(mode="json", exclude_none=True),
    )  # fmt: skip
    return row


def withdraw_charge_rate(ctx: TenantContext, rate_id: UUID, reason: str) -> ChargeRate:
    row = ctx.db.execute(
        select(ChargeRate)
        .where(ChargeRate.tenant_id == ctx.tenant_id, ChargeRate.id == rate_id)
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Rate not found", code="rate_not_found")
    if row.withdrawn_at:
        raise Conflict("This rate is already withdrawn", code="invalid_transition")
    row.withdrawn_at = _now()
    ctx.db.flush()
    audit.record(
        ctx.db,
        ctx.tenant_id,
        ctx.user_id,
        "charge_rate.withdrawn",
        target=("charge_rate", row.id),
        reason=reason,
    )
    return row


def estimate_charges(ctx: TenantContext, shipment_id: UUID) -> ChargeEstimate:
    """Duty, levies and tax from the organisation's own rates. Changes nothing.

    Customs value here is goods plus the freight and insurance recorded for them. Of several rates with the same
    name, the one that started last applies.
    """
    row = get_shipment(ctx, shipment_id)
    day = row.arrived_on or row.expected_arrival or today(ctx)
    items = shipment_items(ctx, [row.id])
    goods = _goods(ctx, row, items)
    if goods.missing:
        raise Conflict("Enter the exchange rate of the order first", code="exchange_rate_missing")
    costs = [c for c in costs_of(ctx, row.id) if c.voided_at is None]
    done = settled(costs)
    carriage = [
        costing.Charge(c.id, c.base_amount, "value", c.order_id)
        for c in costs
        if c.kind in ("freight", "insurance") and (c.stage == "actual" or c.id not in done)
    ]
    rows = [costing.Item(s.id, o.id, goods.base[s.id], s.quantity, None) for s, _, o in items]
    try:
        value = {line.item.id: line.total for line in costing.cost(rows, carriage, "absorb")}
    except costing.CannotAllocate as exc:
        raise Conflict("Goods without a value cannot be estimated", code="cannot_allocate") from exc
    label = _labels(ctx, [i.variant_id for _, i, _ in items])
    codes = {label[i.variant_id][2] for _, i, _ in items} - {None}
    found = ctx.db.execute(
        select(ChargeRate)
        .where(
            ChargeRate.tenant_id == ctx.tenant_id,
            ChargeRate.withdrawn_at.is_(None),
            or_(ChargeRate.hs_code.is_(None), ChargeRate.hs_code.in_(codes)),
            ChargeRate.effective_from <= day,
            func.coalesce(ChargeRate.effective_to, day) >= day,
        )
        .order_by(ChargeRate.effective_from, ChargeRate.created_at)
    ).scalars()
    rates = {(r.hs_code, r.kind, r.name.lower()): r for r in found}
    sums: dict[tuple[str, str], Decimal] = {}
    details: dict[tuple[str, str], list[str]] = {}
    no_code, no_duty = [], []
    for s, i, _ in items:
        product, _, code = label[i.variant_id]
        mine = [r for (hs, _, _), r in rates.items() if hs is None or hs == code]
        if code is None:
            no_code.append(product)
        elif not any(r.kind == "duty" for r in mine):
            no_duty.append(product)
        direct = {r.id: value[s.id] * r.percent / 100 for r in mine if r.basis == "customs_value"}
        on_top = value[s.id] + sum((direct[r.id] for r in mine if r.id in direct and r.kind != "vat"), ZERO)
        for r in mine:
            amount = direct.get(r.id, on_top * r.percent / 100)
            key = (r.kind, r.name)
            sums[key] = sums.get(key, ZERO) + amount
            details.setdefault(key, []).append(
                f"{product}: {r.percent.normalize():f}% of {costing.money(value[s.id] if r.id in direct else on_top):,f}"
            )
    return ChargeEstimate(
        on_date=day, base_currency=ctx.tenant.base_currency,
        customs_value=sum(value.values(), ZERO),
        charges=[
            EstimatedCharge(
                kind=k, name=n, amount=v.quantize(Decimal("0.01"), ROUND_HALF_UP), details=details[k, n]
            )
            for (k, n), v in sorted(sums.items())
        ],
        without_hs_code=no_code, without_duty_rate=no_duty,
    )  # fmt: skip
