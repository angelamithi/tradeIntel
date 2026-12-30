"""Requests, purchase orders, payments to suppliers and receipts.

Lock order everywhere: shipment first, then orders by ID, then stock (`inventory.ledger`). Status of an order after approval follows from what was
received, see `_progress`.
"""

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from app.core.errors import Conflict, NotFound, PermissionDenied, Unprocessable
from app.domains.accounting.lookup import money_account
from app.domains.audit import service as audit
from app.domains.catalogue import service as catalogue
from app.domains.catalogue.models import Unit, Variant
from app.domains.imports.models import LandedCost, Shipment, ShipmentItem
from app.domains.inventory import receiving
from app.domains.purchasing.models import (
    DocumentSequence,
    PurchaseOrder,
    PurchaseOrderEvent,
    PurchaseOrderItem,
    Receipt,
    ReceiptItem,
    Requisition,
    RequisitionItem,
    SupplierPayment,
)
from app.domains.purchasing.schemas import (
    ConfirmIn,
    OrderBase,
    OrderIn,
    OrderItemIn,
    OrderPut,
    PaymentIn,
    ReceiptIn,
    RequisitionIn,
)
from app.domains.sourcing.models import SupplierQuote
from app.domains.sourcing.service import get_supplier, today
from app.security.authz import TenantContext

ZERO = Decimal(0)
RECEIVABLE = ("approved", "confirmed", "partially_received", "received")
PAYABLE = (*RECEIVABLE, "closed")


def _now() -> datetime:
    return datetime.now(UTC)


def next_number(ctx: TenantContext, kind: str, prefix: str | None = None) -> str:
    """Without gaps: the number is only used up if the whole transaction succeeds."""
    year = today(ctx).year
    stmt = insert(DocumentSequence).values(tenant_id=ctx.tenant_id, kind=kind, year=year, last_number=1)
    number = ctx.db.execute(
        stmt.on_conflict_do_update(
            index_elements=["tenant_id", "kind", "year"],
            set_={"last_number": DocumentSequence.last_number + 1},
        ).returning(DocumentSequence.last_number)
    ).scalar_one()
    return f"{prefix or kind}-{year}-{number:04d}"


def _audit(
    ctx: TenantContext, action: str, kind: str, id_: UUID, changes: dict[str, Any], reason: str | None = None
) -> None:
    """No prices or amounts: whoever reads the trail may not be allowed to see costs."""
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, action, target=(kind, id_), changes=changes, reason=reason or None
    )


def _known_variants(ctx: TenantContext, ids: Iterable[UUID]) -> dict[UUID, Variant]:
    wanted = set(ids)
    found = {
        v.id: v
        for v in ctx.db.execute(
            select(Variant).where(Variant.tenant_id == ctx.tenant_id, Variant.id.in_(wanted))
        ).scalars()
    }
    if len(found) != len(wanted):
        raise NotFound("Product not found", code="unknown_product")
    return found


# --- Requests -------------------------------------------------------------------------------------------


def create_requisition(ctx: TenantContext, body: RequisitionIn) -> UUID:
    _known_variants(ctx, (i.variant_id for i in body.items))
    row = Requisition(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "REQ"), status="submitted",
        reason=body.reason, needed_by=body.needed_by, requested_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    ctx.db.add_all(
        RequisitionItem(tenant_id=ctx.tenant_id, requisition_id=row.id, **i.model_dump()) for i in body.items
    )
    ctx.db.flush()
    _audit(
        ctx, "requisition.created", "requisition", row.id, {"number": row.number, "products": len(body.items)}
    )
    return row.id


def sees_all_requisitions(ctx: TenantContext) -> bool:
    return ctx.grants.has("requisition:approve") or ctx.grants.has("purchase:manage")


def _requisition(ctx: TenantContext, requisition_id: UUID) -> Requisition:
    stmt = select(Requisition).where(Requisition.tenant_id == ctx.tenant_id, Requisition.id == requisition_id)
    if not sees_all_requisitions(ctx):
        stmt = stmt.where(Requisition.requested_by == ctx.user_id)
    row = ctx.db.execute(stmt.with_for_update()).scalar_one_or_none()
    if row is None:
        raise NotFound("Request not found", code="requisition_not_found")
    return row


def decide_requisition(ctx: TenantContext, requisition_id: UUID, *, approve: bool, note: str) -> None:
    row = _requisition(ctx, requisition_id)
    if row.requested_by == ctx.user_id:
        raise PermissionDenied(
            "Someone else has to decide on your request",
            code="self_approval",
            permission="requisition:approve",
        )
    if row.status != "submitted":
        raise Conflict(f"This request is already {row.status}", code="invalid_transition")
    row.status = "approved" if approve else "rejected"
    row.decided_by, row.decided_at, row.decision_note = ctx.user_id, _now(), note or None
    ctx.db.flush()
    _audit(ctx, f"requisition.{row.status}", "requisition", row.id, {"number": row.number}, note)


def cancel_requisition(ctx: TenantContext, requisition_id: UUID) -> None:
    row = _requisition(ctx, requisition_id)
    if row.requested_by != ctx.user_id and not ctx.grants.has("purchase:manage"):
        raise PermissionDenied("Only the person who asked can cancel this", permission="purchase:manage")
    if row.status not in ("submitted", "approved"):
        raise Conflict(f"This request is already {row.status}", code="invalid_transition")
    row.status = "cancelled"
    ctx.db.flush()
    _audit(ctx, "requisition.cancelled", "requisition", row.id, {"number": row.number})


# --- Orders ---------------------------------------------------------------------------------------------


def get_order(ctx: TenantContext, order_id: UUID, *, lock: bool = False) -> PurchaseOrder:
    stmt = select(PurchaseOrder).where(PurchaseOrder.tenant_id == ctx.tenant_id, PurchaseOrder.id == order_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = ctx.db.execute(stmt).scalar_one_or_none()
    if row is None:
        raise NotFound("Order not found", code="order_not_found")
    return row


def order_items(ctx: TenantContext, order_ids: Sequence[UUID]) -> list[PurchaseOrderItem]:
    return list(
        ctx.db.execute(
            select(PurchaseOrderItem)
            .where(PurchaseOrderItem.tenant_id == ctx.tenant_id, PurchaseOrderItem.order_id.in_(order_ids))
            .order_by(PurchaseOrderItem.order_id, PurchaseOrderItem.position)
            .execution_options(populate_existing=True)
        ).scalars()
    )


def ordered_units(item: PurchaseOrderItem) -> Decimal:
    return item.quantity * item.units_per_pack


def total_of(order: PurchaseOrder, items: Sequence[PurchaseOrderItem]) -> Decimal:
    return sum((i.quantity * i.unit_price for i in items), ZERO) - order.discount


class Moved:
    """Base units of one order line."""

    def __init__(self) -> None:
        self.accepted = self.rejected = ZERO
        self.shipped = ZERO  # Bound in shipments, see `movements`
        self.direct = ZERO  # Accepted without a shipment

    @property
    def bound(self) -> Decimal:
        return self.shipped + self.direct


def movements(ctx: TenantContext, item_ids: Sequence[UUID]) -> dict[UUID, Moved]:
    """`shipped` counts what was sent. Of a delivered shipment only the accepted part, so that short or refused
    goods can be sent again."""
    out = {i: Moved() for i in item_ids}
    by_shipment: dict[tuple[UUID, UUID | None], Decimal] = {}
    for item_id, shipment_id, received, rejected in ctx.db.execute(
        select(
            ReceiptItem.order_item_id, Receipt.shipment_id, func.sum(ReceiptItem.received),
            func.sum(ReceiptItem.rejected),
        )
        .join(Receipt, (Receipt.tenant_id == ReceiptItem.tenant_id) & (Receipt.id == ReceiptItem.receipt_id))
        .where(
            ReceiptItem.tenant_id == ctx.tenant_id, ReceiptItem.order_item_id.in_(item_ids),
            Receipt.voided_at.is_(None),
        )
        .group_by(ReceiptItem.order_item_id, Receipt.shipment_id)
    ):  # fmt: skip
        out[item_id].accepted += received - rejected
        out[item_id].rejected += rejected
        if shipment_id is None:
            out[item_id].direct += received - rejected
        by_shipment[item_id, shipment_id] = received - rejected
    for item_id, shipment_id, status, quantity in ctx.db.execute(
        select(ShipmentItem.order_item_id, Shipment.id, Shipment.status, ShipmentItem.quantity)
        .join(
            Shipment, (Shipment.tenant_id == ShipmentItem.tenant_id) & (Shipment.id == ShipmentItem.shipment_id)
        )
        .where(
            ShipmentItem.tenant_id == ctx.tenant_id, ShipmentItem.order_item_id.in_(item_ids),
            Shipment.status != "cancelled",
        )
    ):  # fmt: skip
        accepted = by_shipment.get((item_id, shipment_id))
        done = status in ("delivered", "closed") and accepted is not None
        out[item_id].shipped += accepted if done and accepted is not None else quantity
    return out


def _event(
    ctx: TenantContext, order: PurchaseOrder, kind: str, note: str | None = None, snapshot: Any = None
) -> None:
    ctx.db.add(
        PurchaseOrderEvent(
            tenant_id=ctx.tenant_id, order_id=order.id, revision=order.revision, kind=kind, note=note or None,
            snapshot=snapshot, actor_user_id=ctx.user_id,
        )
    )  # fmt: skip
    ctx.db.flush()
    _audit(
        ctx, f"purchase_order.{kind}", "purchase_order", order.id,
        {"number": order.number, "revision": order.revision}, note,
    )  # fmt: skip


def prepared_by(ctx: TenantContext, order: PurchaseOrder) -> set[UUID]:
    """Everyone who had a hand in this revision. None of them can approve it."""
    return set(
        ctx.db.execute(
            select(PurchaseOrderEvent.actor_user_id).where(
                PurchaseOrderEvent.tenant_id == ctx.tenant_id,
                PurchaseOrderEvent.order_id == order.id,
                PurchaseOrderEvent.revision == order.revision,
                PurchaseOrderEvent.kind.in_(("created", "changed", "submitted", "amended")),
            )
        ).scalars()
    )


def _write_items(ctx: TenantContext, order: PurchaseOrder, items: Sequence[OrderItemIn]) -> None:
    variants = _known_variants(ctx, (i.variant_id for i in items))
    units = set(ctx.db.execute(select(Unit.code)).scalars())
    existing = {i.id: i for i in order_items(ctx, [order.id])}
    kept = {i.id for i in items if i.id}
    if kept - existing.keys():
        raise NotFound("Order line not found", code="order_line_not_found")
    moved = movements(ctx, list(existing))
    for id_, line in existing.items():
        if id_ in kept:
            continue
        if _used(ctx, id_):
            raise Conflict("A line that was shipped or received cannot be removed", code="line_in_use")
        ctx.db.execute(
            delete(PurchaseOrderItem).where(
                PurchaseOrderItem.tenant_id == ctx.tenant_id, PurchaseOrderItem.id == line.id
            )
        )
    for position, item in enumerate(items):
        variant = variants[item.variant_id]
        if item.unit_code not in units:
            raise Unprocessable("Unknown unit", code="unknown_unit")
        known = catalogue.units_in(ctx.db, ctx.tenant_id, variant, item.unit_code)
        size = Decimal(1) if item.unit_code == variant.base_unit_code else item.units_per_pack or known
        if size is None:
            raise catalogue.PackSizeRequired(
                f"How many {variant.base_unit_code} does one {item.unit_code} hold?"
            )
        if item.quote_id:
            found = select(SupplierQuote.id).where(
                SupplierQuote.tenant_id == ctx.tenant_id, SupplierQuote.id == item.quote_id,
                SupplierQuote.supplier_id == order.supplier_id, SupplierQuote.variant_id == item.variant_id,
            )  # fmt: skip
            if not ctx.db.execute(found).first():
                raise NotFound("Offer not found", code="quote_not_found")
        values = {
            "quote_id": item.quote_id, "position": position, "unit_code": item.unit_code, "units_per_pack": size,
            "quantity": item.quantity, "unit_price": item.unit_price,
        }  # fmt: skip
        if item.id:
            line = existing[item.id]
            if line.variant_id != item.variant_id:
                raise Conflict("The product of a line cannot be changed", code="line_product_fixed")
            m = moved[item.id]
            if item.quantity * size < max(m.bound, m.accepted):
                raise Conflict(
                    "The quantity cannot be lower than what was shipped or received", code="below_shipped"
                )
            for name, value in values.items():
                setattr(line, name, value)
        else:
            ctx.db.add(
                PurchaseOrderItem(
                    id=uuid4(),
                    tenant_id=ctx.tenant_id,
                    order_id=order.id,
                    variant_id=item.variant_id,
                    **values,
                )
            )
    ctx.db.flush()


def _used(ctx: TenantContext, item_id: UUID) -> bool:
    """Also by cancelled shipments and voided receipts, which stay as history."""
    return any(
        ctx.db.execute(
            select(1).select_from(t).where(t.tenant_id == ctx.tenant_id, t.order_item_id == item_id).limit(1)
        ).first()
        for t in (ShipmentItem, ReceiptItem)
    )


_FIELDS = set(OrderBase.model_fields) - {"items"}


def create_order(ctx: TenantContext, body: OrderIn) -> UUID:
    supplier = get_supplier(ctx, body.supplier_id)
    if not supplier.is_active:
        raise Conflict("This supplier is archived", code="supplier_archived")
    if body.requisition_id:
        request = _requisition(ctx, body.requisition_id)
        if request.status != "approved":
            raise Conflict("This request is not approved", code="invalid_transition")
        request.status = "ordered"
    order = PurchaseOrder(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "PO"), supplier_id=supplier.id,
        requisition_id=body.requisition_id, status="draft", revision=1, version=1, prepared_by=ctx.user_id,
        **body.model_dump(include=_FIELDS),
    )  # fmt: skip
    ctx.db.add(order)
    ctx.db.flush()
    _write_items(ctx, order, body.items)
    _event(ctx, order, "created")
    return order.id


def _draft(ctx: TenantContext, order_id: UUID, version: int) -> PurchaseOrder:
    order = get_order(ctx, order_id, lock=True)
    if order.status != "draft":
        raise Conflict("Only a draft can be changed", code="invalid_transition")
    _same_version(order, version)
    return order


def _same_version(order: PurchaseOrder, version: int) -> None:
    if order.version != version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")


def update_order(ctx: TenantContext, order_id: UUID, body: OrderPut) -> None:
    order = _draft(ctx, order_id, body.version)
    if order.currency != body.currency and (_paid(ctx, order.id, count=True) or _arrived(ctx, order.id)):
        raise Conflict("The currency cannot change after a payment or a receipt", code="currency_in_use")
    for name, value in body.model_dump(include=_FIELDS).items():
        setattr(order, name, value)
    order.version += 1
    order.prepared_by = ctx.user_id
    _write_items(ctx, order, body.items)
    _event(ctx, order, "changed")


def submit_order(ctx: TenantContext, order_id: UUID, version: int) -> None:
    order = _draft(ctx, order_id, version)
    order.status, order.prepared_by = "pending", ctx.user_id
    ctx.db.flush()
    _event(ctx, order, "submitted")


def approve_order(ctx: TenantContext, order_id: UUID, version: int) -> None:
    order = get_order(ctx, order_id, lock=True)
    if order.status != "pending":
        raise Conflict("This order does not wait for approval", code="invalid_transition")
    _same_version(order, version)
    if ctx.user_id in prepared_by(ctx, order):
        raise PermissionDenied(
            "Someone who did not prepare this order has to approve it",
            code="self_approval",
            permission="purchase:approve",
        )
    order.approved_by, order.approved_at = ctx.user_id, _now()
    order.status = "approved"
    ctx.db.flush()
    _event(ctx, order, "approved")
    _progress(ctx, order)


def reject_order(ctx: TenantContext, order_id: UUID, version: int, reason: str) -> None:
    """Back to draft. Whoever prepared it may also take it back."""
    order = get_order(ctx, order_id, lock=True)
    if order.status != "pending":
        raise Conflict("This order does not wait for approval", code="invalid_transition")
    _same_version(order, version)
    order.status = "draft"
    ctx.db.flush()
    _event(ctx, order, "returned", reason)


def snapshot(order: PurchaseOrder, items: Sequence[PurchaseOrderItem]) -> dict[str, Any]:
    head = {
        c.key: getattr(order, c.key)
        for c in PurchaseOrder.__table__.columns
        if c.key not in ("tenant_id", "created_at", "updated_at")
    }
    lines = [
        {c.key: getattr(i, c.key) for c in PurchaseOrderItem.__table__.columns if c.key != "tenant_id"}
        for i in items
    ]
    return {
        **{k: None if v is None else str(v) for k, v in head.items()},
        "items": [{k: None if v is None else str(v) for k, v in line.items()} for line in lines],
    }


def amend_order(ctx: TenantContext, order_id: UUID, version: int, reason: str) -> None:
    """Open an approved order for changes. It cannot be received or paid until it is approved again."""
    order = get_order(ctx, order_id, lock=True)
    if order.status not in RECEIVABLE:
        raise Conflict("Only an approved, open order can be amended", code="invalid_transition")
    _same_version(order, version)
    if costed(ctx, order.id):
        raise Conflict(
            "A shipment with these goods has a landed cost that is submitted or approved. Reopen it first",
            code="landed_cost_exists",
        )
    old = snapshot(order, order_items(ctx, [order.id]))
    order.revision += 1
    order.version += 1
    order.status = "draft"
    order.approved_by = order.approved_at = order.confirmed_on = order.supplier_reference = None
    ctx.db.flush()
    _event(ctx, order, "amended", reason, old)


def costed(ctx: TenantContext, order_id: UUID) -> bool:
    stmt = (
        select(LandedCost.id)
        .join(
            Shipment, (Shipment.tenant_id == LandedCost.tenant_id) & (Shipment.id == LandedCost.shipment_id)
        )
        .join(
            ShipmentItem,
            (ShipmentItem.tenant_id == Shipment.tenant_id) & (ShipmentItem.shipment_id == Shipment.id),
        )
        .join(
            PurchaseOrderItem,
            (PurchaseOrderItem.tenant_id == ShipmentItem.tenant_id)
            & (PurchaseOrderItem.id == ShipmentItem.order_item_id),
        )
        .where(
            LandedCost.tenant_id == ctx.tenant_id,
            PurchaseOrderItem.order_id == order_id,
            (LandedCost.status == "submitted")
            | ((LandedCost.status == "approved") & Shipment.costing_open.is_(False)),
        )
        .limit(1)
    )
    return ctx.db.execute(stmt).first() is not None


def confirm_order(ctx: TenantContext, order_id: UUID, body: ConfirmIn) -> None:
    order = get_order(ctx, order_id, lock=True)
    if order.status not in ("approved", "confirmed", "partially_received"):
        raise Conflict("Only an approved, open order can be confirmed", code="invalid_transition")
    if body.confirmed_on > today(ctx):
        raise Unprocessable("The date is in the future", code="future_date")
    order.confirmed_on, order.supplier_reference = body.confirmed_on, body.supplier_reference
    if body.expected_on:
        order.expected_on = body.expected_on
    ctx.db.flush()
    _event(ctx, order, "confirmed", body.supplier_reference)
    _progress(ctx, order)


def _progress(ctx: TenantContext, order: PurchaseOrder) -> None:
    items = order_items(ctx, [order.id])
    moved = movements(ctx, [i.id for i in items])
    if all(moved[i.id].accepted >= ordered_units(i) for i in items):
        order.status = "received"
    elif any(moved[i.id].accepted > 0 for i in items):
        order.status = "partially_received"
    else:
        order.status = "confirmed" if order.confirmed_on else "approved"
    ctx.db.flush()


def close_order(ctx: TenantContext, order_id: UUID, reason: str) -> None:
    """No more goods will come. Short of the full quantity this needs a reason."""
    order = get_order(ctx, order_id, lock=True)
    if order.status not in ("partially_received", "received"):
        raise Conflict("Only an order with received goods can be closed", code="invalid_transition")
    if order.status == "partially_received" and len(reason) < 3:
        raise Unprocessable("Say why the rest will not come", code="reason_required")
    if _open_shipments(ctx, order.id):
        raise Conflict("Goods of this order are still on the way", code="shipment_open")
    order.status = "closed"
    ctx.db.flush()
    _event(ctx, order, "closed", reason)


def cancel_order(ctx: TenantContext, order_id: UUID, reason: str) -> None:
    order = get_order(ctx, order_id, lock=True)
    if order.status not in ("draft", "pending", "approved", "confirmed"):
        raise Conflict(f"An order that is {order.status} cannot be cancelled", code="invalid_transition")
    items = order_items(ctx, [order.id])
    if any(m.accepted > 0 for m in movements(ctx, [i.id for i in items]).values()):
        raise Conflict("Goods were received. Close the order instead", code="goods_received")
    if _open_shipments(ctx, order.id):
        raise Conflict("Goods of this order are still in a shipment", code="shipment_open")
    if _paid(ctx, order.id) != 0:
        raise Conflict("Record the refund of what was paid first", code="payment_outstanding")
    order.status = "cancelled"
    if order.requisition_id:
        request = ctx.db.execute(
            select(Requisition)
            .where(Requisition.tenant_id == ctx.tenant_id, Requisition.id == order.requisition_id)
            .with_for_update()
        ).scalar_one()
        if request.status == "ordered":
            request.status = "approved"
    ctx.db.flush()
    _event(ctx, order, "cancelled", reason)


def _open_shipments(ctx: TenantContext, order_id: UUID) -> bool:
    stmt = (
        select(ShipmentItem.id)
        .join(
            Shipment,
            (Shipment.tenant_id == ShipmentItem.tenant_id) & (Shipment.id == ShipmentItem.shipment_id),
        )
        .join(
            PurchaseOrderItem,
            (PurchaseOrderItem.tenant_id == ShipmentItem.tenant_id)
            & (PurchaseOrderItem.id == ShipmentItem.order_item_id),
        )
        .where(
            ShipmentItem.tenant_id == ctx.tenant_id,
            PurchaseOrderItem.order_id == order_id,
            Shipment.status.not_in(("delivered", "closed", "cancelled")),
        )
        .limit(1)
    )
    return ctx.db.execute(stmt).first() is not None


# --- Payments -------------------------------------------------------------------------------------------


def _arrived(ctx: TenantContext, order_id: UUID) -> bool:
    stmt = select(Receipt.id).where(Receipt.tenant_id == ctx.tenant_id, Receipt.order_id == order_id)
    return ctx.db.execute(stmt.limit(1)).first() is not None


def _paid(ctx: TenantContext, order_id: UUID, *, count: bool = False) -> Decimal:
    what: Any = func.count() if count else func.coalesce(func.sum(SupplierPayment.amount), 0)
    return Decimal(
        ctx.db.execute(
            select(what)
            .select_from(SupplierPayment)
            .where(SupplierPayment.tenant_id == ctx.tenant_id, SupplierPayment.order_id == order_id)
        ).scalar_one()
    )


def _credited(ctx: TenantContext, order_id: UUID) -> Decimal:
    """Credit notes of the supplier that were not reversed."""
    reversal = aliased(SupplierPayment)
    return ctx.db.execute(
        select(func.coalesce(func.sum(SupplierPayment.amount), 0))
        .outerjoin(
            reversal,
            (reversal.tenant_id == SupplierPayment.tenant_id) & (reversal.reverses_id == SupplierPayment.id),
        )
        .where(
            SupplierPayment.tenant_id == ctx.tenant_id, SupplierPayment.order_id == order_id,
            SupplierPayment.kind == "credit", reversal.id.is_(None),
        )
    ).scalar_one()  # fmt: skip


def record_payment(ctx: TenantContext, order_id: UUID, body: PaymentIn) -> UUID:
    order = get_order(ctx, order_id, lock=True)
    if order.status not in PAYABLE and not (body.kind == "refund" and order.revision > 1):
        raise Conflict("Only an approved order can be paid", code="invalid_transition")
    if body.paid_on > today(ctx):
        raise Unprocessable("The payment cannot be dated in the future", code="future_date")
    paid, amount = _paid(ctx, order.id), -body.amount if body.kind == "refund" else body.amount
    if paid + amount < 0:
        raise Conflict("More would be refunded than was paid", code="refund_too_high")
    total = total_of(order, order_items(ctx, [order.id]))
    if body.kind == "credit":  # May come after everything was paid. Then the supplier owes us a refund
        if _credited(ctx, order.id) + amount > total:
            raise Conflict("This is more than the order costs", code="overpayment")
    elif amount > 0 and paid + amount > total:
        raise Conflict("This is more than the order still costs", code="overpayment")
    if body.money_account_id:
        money_account(ctx, body.money_account_id)
    base = ctx.tenant.base_currency
    rate = Decimal(1) if order.currency == base else body.exchange_rate
    rate = rate or catalogue.rate_on(ctx.db, ctx.tenant_id, order.currency, base, body.paid_on)
    if rate is None:
        raise Unprocessable(
            f"Enter what one {order.currency} cost on that day in {base}", code="exchange_rate_required"
        )
    row = SupplierPayment(
        id=uuid4(), tenant_id=ctx.tenant_id, order_id=order.id, kind=body.kind, amount=amount, exchange_rate=rate,
        base_currency=base, paid_on=body.paid_on, reference=body.reference, note=body.note,
        money_account_id=body.money_account_id, recorded_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    _audit(
        ctx, "supplier_payment.recorded", "supplier_payment", row.id,
        {"order": order.number, "kind": body.kind},
    )  # fmt: skip
    return row.id


def reverse_payment(ctx: TenantContext, order_id: UUID, payment_id: UUID, reason: str) -> None:
    order = get_order(ctx, order_id, lock=True)
    row = ctx.db.execute(
        select(SupplierPayment).where(
            SupplierPayment.tenant_id == ctx.tenant_id,
            SupplierPayment.id == payment_id,
            SupplierPayment.order_id == order_id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Payment not found", code="payment_not_found")
    done = select(SupplierPayment.id).where(
        SupplierPayment.tenant_id == ctx.tenant_id, SupplierPayment.reverses_id == payment_id
    )
    if row.kind == "reversal" or ctx.db.execute(done).first():
        raise Conflict("This payment was already reversed", code="invalid_transition")
    if _paid(ctx, order.id) - row.amount < 0:
        raise Conflict("Reverse the refund first", code="refund_too_high")
    ctx.db.add(
        SupplierPayment(
            tenant_id=ctx.tenant_id, order_id=order_id, kind="reversal", amount=-row.amount,
            exchange_rate=row.exchange_rate, base_currency=row.base_currency, paid_on=today(ctx),
            reference=row.reference, note=reason, reverses_id=row.id, recorded_by=ctx.user_id,
            money_account_id=row.money_account_id,
        )
    )  # fmt: skip
    ctx.db.flush()
    _audit(ctx, "supplier_payment.reversed", "supplier_payment", row.id, {"order": order.number}, reason)


# --- Receipts -------------------------------------------------------------------------------------------


def _shipment(ctx: TenantContext, shipment_id: UUID) -> Shipment:
    row = ctx.db.execute(
        select(Shipment)
        .where(Shipment.tenant_id == ctx.tenant_id, Shipment.id == shipment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Shipment not found", code="shipment_not_found")
    return row


def _costing_free(ctx: TenantContext, shipment: Shipment) -> None:
    waiting = select(LandedCost.id).where(
        LandedCost.tenant_id == ctx.tenant_id,
        LandedCost.shipment_id == shipment.id,
        LandedCost.status == "submitted",
    )
    if not shipment.costing_open or ctx.db.execute(waiting).first():
        raise Conflict(
            "The landed cost of this shipment is submitted or approved. Reopen it first",
            code="landed_cost_exists",
        )


def lock_for_receipt(ctx: TenantContext, shipment_id: UUID | None, order_id: UUID) -> None:
    if shipment_id:
        _shipment(ctx, shipment_id)
    get_order(ctx, order_id, lock=True)


def receive(ctx: TenantContext, body: ReceiptIn) -> UUID:
    shipment = _shipment(ctx, body.shipment_id) if body.shipment_id else None
    order = get_order(ctx, body.order_id, lock=True)
    if order.status not in RECEIVABLE:
        raise Conflict("Goods can be received for an approved, open order only", code="invalid_transition")
    if body.received_on > today(ctx):
        raise Unprocessable("The date is in the future", code="future_date")
    items = {i.id: i for i in order_items(ctx, [order.id])}
    if {i.order_item_id for i in body.items} - items.keys():
        raise NotFound("Order line not found", code="order_line_not_found")
    in_shipment: dict[UUID, Decimal] = {}
    if shipment:
        _costing_free(ctx, shipment)
        if shipment.status in ("planned", "closed", "cancelled"):
            raise Conflict(f"The shipment is {shipment.status}", code="invalid_transition")
        in_shipment = {
            i: q
            for i, q in ctx.db.execute(
                select(ShipmentItem.order_item_id, ShipmentItem.quantity).where(
                    ShipmentItem.tenant_id == ctx.tenant_id, ShipmentItem.shipment_id == shipment.id
                )
            )
        }
        if {i.order_item_id for i in body.items} - in_shipment.keys():
            raise Unprocessable("This product is not in the shipment", code="not_in_shipment")
    moved = movements(ctx, list(items))
    over = [
        i.order_item_id
        for i in body.items
        if moved[i.order_item_id].accepted + i.received - i.rejected > ordered_units(items[i.order_item_id])
    ]
    if over:
        if not body.over_receipt_reason:
            raise Conflict(
                "More would be accepted than was ordered. Refuse the rest, or give a reason",
                code="over_receipt",
                extra={"order_item_ids": [str(i) for i in over]},
            )
        ctx.check("purchase:over_receive")
    row = Receipt(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "GRN"), order_id=order.id,
        shipment_id=body.shipment_id, received_on=body.received_on, note=body.note,
        over_receipt_reason=body.over_receipt_reason if over else None, received_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    ctx.db.add_all(
        ReceiptItem(
            tenant_id=ctx.tenant_id, receipt_id=row.id, order_item_id=i.order_item_id, received=i.received,
            rejected=i.rejected, rejection_reason=i.rejection_reason if i.rejected else None,
        )
        for i in body.items
    )  # fmt: skip
    ctx.db.flush()
    _progress(ctx, order)
    if warehouse := receiving.warehouse_for(ctx, body.warehouse_id):
        labels = {i.order_item_id: receiving.Labels(i.hold, i.lot, i.expires_on) for i in body.items}
        receiving.book(ctx, row, warehouse, labels)
    _audit(
        ctx, "goods_receipt.created", "goods_receipt", row.id,
        {"number": row.number, "order": order.number, "over_receipt": bool(over)}, row.over_receipt_reason,
    )  # fmt: skip
    return row.id


def void_receipt(ctx: TenantContext, receipt_id: UUID, reason: str) -> None:
    found = ctx.db.execute(
        select(Receipt.order_id, Receipt.shipment_id).where(
            Receipt.tenant_id == ctx.tenant_id, Receipt.id == receipt_id
        )
    ).one_or_none()
    if found is None:
        raise NotFound("Receipt not found", code="receipt_not_found")
    if found.shipment_id:
        _costing_free(ctx, _shipment(ctx, found.shipment_id))
    order = get_order(ctx, found.order_id, lock=True)
    row = ctx.db.execute(
        select(Receipt)
        .where(Receipt.tenant_id == ctx.tenant_id, Receipt.id == receipt_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    if row.voided_at:
        raise Conflict("This receipt is already voided", code="invalid_transition")
    if order.status not in RECEIVABLE:
        raise Conflict("The order is not open", code="invalid_transition")
    receiving.unbook(ctx, row)
    row.voided_at, row.voided_by, row.void_reason = _now(), ctx.user_id, reason
    ctx.db.flush()
    _progress(ctx, order)
    _audit(ctx, "goods_receipt.voided", "goods_receipt", row.id, {"number": row.number}, reason)


PAID = (
    select(func.coalesce(func.sum(SupplierPayment.amount), 0))
    .where(SupplierPayment.tenant_id == PurchaseOrder.tenant_id, SupplierPayment.order_id == PurchaseOrder.id)
    .correlate(PurchaseOrder)
    .scalar_subquery()
)
TOTAL = (
    select(func.coalesce(func.sum(PurchaseOrderItem.quantity * PurchaseOrderItem.unit_price), 0))
    .where(
        PurchaseOrderItem.tenant_id == PurchaseOrder.tenant_id, PurchaseOrderItem.order_id == PurchaseOrder.id
    )
    .correlate(PurchaseOrder)
    .scalar_subquery()
    - PurchaseOrder.discount
)
LATE = case(
    (
        PurchaseOrder.status.in_(("approved", "confirmed", "partially_received"))
        & (PurchaseOrder.expected_on < func.current_date()),
        True,
    ),
    else_=False,
)
