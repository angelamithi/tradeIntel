from collections.abc import Sequence
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.api.deps import require
from app.core import idempotency
from app.core.errors import NotFound
from app.core.idempotency import IdempotencyKey, RequiredIdempotencyKey
from app.core.pagination import Page, PageParams, fetch_page, page_params, paginate
from app.domains.access.schemas import ReasonIn
from app.domains.catalogue.models import Product, Variant
from app.domains.identity.models import User
from app.domains.imports.models import Shipment
from app.domains.inventory.models import Warehouse
from app.domains.purchasing import service
from app.domains.purchasing.models import (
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
    CloseIn,
    ConfirmIn,
    DecisionIn,
    OrderEventOut,
    OrderIn,
    OrderItemOut,
    OrderOut,
    OrderPut,
    OrderRow,
    OrderStatus,
    PaymentIn,
    PaymentOut,
    ReceiptIn,
    ReceiptItemOut,
    ReceiptOut,
    RejectOrderIn,
    RequisitionIn,
    RequisitionItemOut,
    RequisitionOut,
    VersionIn,
)
from app.domains.sourcing.models import Supplier
from app.security.authz import TenantContext

router = APIRouter(tags=["purchasing"])
Paging = Annotated[PageParams, Depends(page_params)]
Request = Annotated[TenantContext, require("requisition:create")]
Requests = Annotated[TenantContext, require("requisition:create", "requisition:approve", "purchase:manage")]
View = Annotated[
    TenantContext, require("purchase:read_cost", "purchase:manage", "purchase:approve", "purchase:receive")
]
Manage = Annotated[TenantContext, require("purchase:manage")]
Approve = Annotated[TenantContext, require("purchase:approve")]
Receive = Annotated[TenantContext, require("purchase:receive")]
Pay = Annotated[TenantContext, require("payment:record")]


def sees_prices(ctx: TenantContext) -> bool:
    return any(ctx.grants.has(p) for p in ("purchase:read_cost", "purchase:manage", "purchase:approve"))


def names(ctx: TenantContext, variant_ids: Any) -> dict[UUID, tuple[str, str, str, str | None]]:
    rows = ctx.db.execute(
        select(Variant.id, Product.name, Variant.name, Variant.base_unit_code, Variant.sku, Variant.hs_code)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(Variant.tenant_id == ctx.tenant_id, Variant.id.in_(variant_ids))
    )
    return {i: (f"{product}, {name}", unit, sku, hs) for i, product, name, unit, sku, hs in rows}


# --- Requests ---


def _requisitions(ctx: TenantContext) -> Any:
    asked, decided = aliased(User), aliased(User)
    stmt = (
        select(Requisition, asked.full_name, decided.full_name)
        .join(asked, asked.id == Requisition.requested_by)
        .outerjoin(decided, decided.id == Requisition.decided_by)
        .where(Requisition.tenant_id == ctx.tenant_id)
    )
    return stmt if service.sees_all_requisitions(ctx) else stmt.where(Requisition.requested_by == ctx.user_id)


def _requisition_out(ctx: TenantContext, rows: Sequence[Any]) -> list[RequisitionOut]:
    items: dict[UUID, list[RequisitionItem]] = {r[0].id: [] for r in rows}
    for i in ctx.db.execute(
        select(RequisitionItem)
        .where(RequisitionItem.tenant_id == ctx.tenant_id, RequisitionItem.requisition_id.in_(items))
        .order_by(RequisitionItem.id)
    ).scalars():
        items[i.requisition_id].append(i)
    label = names(ctx, {i.variant_id for part in items.values() for i in part})
    return [
        RequisitionOut(
            id=r.id, number=r.number, status=r.status, reason=r.reason, needed_by=r.needed_by,
            requested_by_name=asked, is_mine=r.requested_by == ctx.user_id, decided_by_name=decided,
            decision_note=r.decision_note, created_at=r.created_at,
            items=[
                RequisitionItemOut(
                    variant_id=i.variant_id, product=label[i.variant_id][0], base_unit_code=label[i.variant_id][1],
                    quantity=i.quantity,
                )
                for i in items[r.id]
            ],
        )
        for r, asked, decided in rows
    ]  # fmt: skip


def _requisition(ctx: TenantContext, requisition_id: UUID) -> RequisitionOut:
    rows = ctx.db.execute(_requisitions(ctx).where(Requisition.id == requisition_id)).all()
    if not rows:
        raise NotFound("Request not found", code="requisition_not_found")
    return _requisition_out(ctx, rows)[0]


@router.get("/requisitions")
def list_requisitions(ctx: Requests, page: Paging, open_only: bool = False) -> Page[RequisitionOut]:
    """All requests for people who decide or buy, otherwise the person's own."""
    stmt = _requisitions(ctx)
    if open_only:
        stmt = stmt.where(Requisition.status.in_(("submitted", "approved")))
    rows, cursor = fetch_page(ctx.db, stmt, Requisition, page)
    return Page(items=_requisition_out(ctx, rows), next_cursor=cursor)


@router.post("/requisitions", status_code=201)
def create_requisition(
    body: RequisitionIn, response: Response, ctx: Request, key: IdempotencyKey = None
) -> RequisitionOut:
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation="POST /requisitions",
        body=body, model=RequisitionOut, action=lambda: _requisition(ctx, service.create_requisition(ctx, body)),
    )  # fmt: skip


@router.post("/requisitions/{requisition_id}/approve")
def approve_requisition(
    requisition_id: UUID, body: DecisionIn, ctx: Annotated[TenantContext, require("requisition:approve")]
) -> RequisitionOut:
    service.decide_requisition(ctx, requisition_id, approve=True, note=body.note)
    return _requisition(ctx, requisition_id)


@router.post("/requisitions/{requisition_id}/reject")
def reject_requisition(
    requisition_id: UUID, body: ReasonIn, ctx: Annotated[TenantContext, require("requisition:approve")]
) -> RequisitionOut:
    service.decide_requisition(ctx, requisition_id, approve=False, note=body.reason)
    return _requisition(ctx, requisition_id)


@router.post("/requisitions/{requisition_id}/cancel")
def cancel_requisition(requisition_id: UUID, ctx: Requests) -> RequisitionOut:
    service.cancel_requisition(ctx, requisition_id)
    return _requisition(ctx, requisition_id)


# --- Orders ---


def _orders(ctx: TenantContext) -> Any:
    stmt = (
        select(PurchaseOrder, Supplier.name, service.TOTAL, service.PAID, service.LATE)
        .join(
            Supplier,
            (Supplier.tenant_id == PurchaseOrder.tenant_id) & (Supplier.id == PurchaseOrder.supplier_id),
        )
        .where(PurchaseOrder.tenant_id == ctx.tenant_id)
    )
    # Who only receives goods sees orders that goods can be received for.
    return stmt if sees_prices(ctx) else stmt.where(PurchaseOrder.status.in_(service.RECEIVABLE))


def _row(ctx: TenantContext, row: Any) -> dict[str, Any]:
    o, supplier, total, paid, late = row
    show = sees_prices(ctx)
    return {
        "id": o.id, "number": o.number, "supplier_id": o.supplier_id, "supplier_name": supplier, "status": o.status,
        "revision": o.revision, "currency": o.currency, "total": total if show else None,
        "paid": paid if show else None, "balance": total - paid if show else None, "expected_on": o.expected_on,
        "is_late": late, "created_at": o.created_at,
    }  # fmt: skip


def _payments(ctx: TenantContext, order_id: UUID) -> list[PaymentOut]:
    rows = ctx.db.execute(
        select(SupplierPayment, User.full_name)
        .join(User, User.id == SupplierPayment.recorded_by)
        .where(SupplierPayment.tenant_id == ctx.tenant_id, SupplierPayment.order_id == order_id)
        .order_by(SupplierPayment.created_at, SupplierPayment.id)
    ).all()
    reversed_ids = {p.reverses_id for p, _ in rows}
    return [
        PaymentOut(
            id=p.id, kind=p.kind, amount=p.amount, exchange_rate=p.exchange_rate, base_currency=p.base_currency,
            base_amount=round(p.amount * p.exchange_rate, 2), paid_on=p.paid_on, reference=p.reference, note=p.note,
            reverses_id=p.reverses_id, is_reversed=p.id in reversed_ids, recorded_by_name=name,
            created_at=p.created_at,
        )
        for p, name in rows
    ]  # fmt: skip


def order_out(ctx: TenantContext, order_id: UUID) -> OrderOut:
    row = ctx.db.execute(
        _orders(ctx).where(PurchaseOrder.id == order_id).execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise NotFound("Order not found", code="order_not_found")
    o: PurchaseOrder = row[0]
    show = sees_prices(ctx)
    items = service.order_items(ctx, [o.id])
    moved = service.movements(ctx, [i.id for i in items])
    label = names(ctx, {i.variant_id for i in items})
    approver = ctx.db.execute(select(User.full_name).where(User.id == o.approved_by)).scalar()
    request = ctx.db.execute(
        select(Requisition.number).where(
            Requisition.tenant_id == ctx.tenant_id, Requisition.id == o.requisition_id
        )
    ).scalar()
    events = []
    if show:
        events = [
            OrderEventOut(
                revision=e.revision, kind=e.kind, note=e.note, actor_name=name, created_at=e.created_at,
                has_snapshot=e.kind == "amended",
            )
            for e, name in ctx.db.execute(
                select(PurchaseOrderEvent, User.full_name)
                .join(User, User.id == PurchaseOrderEvent.actor_user_id)
                .where(PurchaseOrderEvent.tenant_id == ctx.tenant_id, PurchaseOrderEvent.order_id == o.id)
                .order_by(PurchaseOrderEvent.created_at, PurchaseOrderEvent.id)
            )
        ]  # fmt: skip
    due = round(row[2] * o.deposit_percent / 100, 2) if show and o.deposit_percent is not None else None
    return OrderOut(
        **_row(ctx, row), version=o.version, requisition_id=o.requisition_id, requisition_number=request,
        discount=o.discount if show else None, incoterm=o.incoterm, named_place=o.named_place,
        payment_terms=o.payment_terms if show else "", deposit_percent=o.deposit_percent if show else None,
        deposit_due=due, notes=o.notes if show else "", approved_by_name=approver, approved_at=o.approved_at,
        confirmed_on=o.confirmed_on, supplier_reference=o.supplier_reference,
        can_approve=o.status == "pending"
        and ctx.grants.has("purchase:approve")
        and ctx.user_id not in service.prepared_by(ctx, o),
        items=[
            OrderItemOut(
                id=i.id, variant_id=i.variant_id, product=label[i.variant_id][0], base_unit_code=label[i.variant_id][1],
                sku=label[i.variant_id][2], hs_code=label[i.variant_id][3], unit_code=i.unit_code,
                units_per_pack=i.units_per_pack, quantity=i.quantity, unit_price=i.unit_price if show else None,
                line_total=i.quantity * i.unit_price if show else None, ordered_units=service.ordered_units(i),
                shipped_units=moved[i.id].shipped, accepted_units=moved[i.id].accepted,
                rejected_units=moved[i.id].rejected,
                outstanding_units=max(service.ordered_units(i) - moved[i.id].accepted, service.ZERO),
                quote_id=i.quote_id if show else None,
            )
            for i in items
        ],
        payments=_payments(ctx, o.id) if show else None, events=events,
    )  # fmt: skip


@router.get("/purchase-orders")
def list_orders(
    ctx: View,
    page: Paging,
    status: Annotated[list[OrderStatus] | None, Query(max_length=8)] = None,
    supplier_id: UUID | None = None,
    q: Annotated[str | None, Query(max_length=60)] = None,
) -> Page[OrderRow]:
    stmt = _orders(ctx)
    if status:
        stmt = stmt.where(PurchaseOrder.status.in_(status))
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    if q:
        stmt = stmt.where(
            PurchaseOrder.number.icontains(q, autoescape=True) | Supplier.name.icontains(q, autoescape=True)
        )
    return paginate(ctx.db, stmt, PurchaseOrder, page, lambda r: OrderRow(**_row(ctx, r)))


@router.post("/purchase-orders", status_code=201)
def create_order(body: OrderIn, response: Response, ctx: Manage, key: IdempotencyKey = None) -> OrderOut:
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation="POST /purchase-orders",
        body=body, model=OrderOut, action=lambda: order_out(ctx, service.create_order(ctx, body)),
    )  # fmt: skip


@router.get("/purchase-orders/{order_id}")
def get_order(order_id: UUID, ctx: View) -> OrderOut:
    return order_out(ctx, order_id)


@router.put("/purchase-orders/{order_id}")
def update_order(order_id: UUID, body: OrderPut, ctx: Manage) -> OrderOut:
    service.update_order(ctx, order_id, body)
    return order_out(ctx, order_id)


@router.get("/purchase-orders/{order_id}/revisions/{revision}")
def get_revision(
    order_id: UUID, revision: int, ctx: Annotated[TenantContext, require("purchase:read_cost")]
) -> dict[str, Any]:
    """The order as it was before it was amended. `revision` is the one that was replaced."""
    found: dict[str, Any] | None = ctx.db.execute(
        select(PurchaseOrderEvent.snapshot).where(
            PurchaseOrderEvent.tenant_id == ctx.tenant_id,
            PurchaseOrderEvent.order_id == order_id,
            PurchaseOrderEvent.kind == "amended",
            PurchaseOrderEvent.snapshot["revision"].astext == str(revision),
        )
    ).scalar_one_or_none()
    if found is None:
        raise NotFound("Revision not found")
    return found


@router.post("/purchase-orders/{order_id}/submit")
def submit_order(order_id: UUID, body: VersionIn, ctx: Manage) -> OrderOut:
    service.submit_order(ctx, order_id, body.version)
    return order_out(ctx, order_id)


@router.post("/purchase-orders/{order_id}/approve")
def approve_order(order_id: UUID, body: VersionIn, ctx: Approve) -> OrderOut:
    service.approve_order(ctx, order_id, body.version)
    return order_out(ctx, order_id)


@router.post("/purchase-orders/{order_id}/return")
def return_order(
    order_id: UUID,
    body: RejectOrderIn,
    ctx: Annotated[TenantContext, require("purchase:approve", "purchase:manage")],
) -> OrderOut:
    """Send an order that waits for approval back to draft."""
    service.reject_order(ctx, order_id, body.version, body.reason)
    return order_out(ctx, order_id)


@router.post("/purchase-orders/{order_id}/amend")
def amend_order(order_id: UUID, body: RejectOrderIn, ctx: Manage) -> OrderOut:
    service.amend_order(ctx, order_id, body.version, body.reason)
    return order_out(ctx, order_id)


@router.post("/purchase-orders/{order_id}/confirm")
def confirm_order(order_id: UUID, body: ConfirmIn, ctx: Manage) -> OrderOut:
    """Record that the supplier accepted the order."""
    service.confirm_order(ctx, order_id, body)
    return order_out(ctx, order_id)


@router.post("/purchase-orders/{order_id}/close")
def close_order(order_id: UUID, body: CloseIn, ctx: Manage) -> OrderOut:
    service.close_order(ctx, order_id, body.reason)
    return order_out(ctx, order_id)


@router.post("/purchase-orders/{order_id}/cancel")
def cancel_order(order_id: UUID, body: ReasonIn, ctx: Manage) -> OrderOut:
    service.cancel_order(ctx, order_id, body.reason)
    return order_out(ctx, order_id)


@router.post("/purchase-orders/{order_id}/payments", status_code=201)
def record_payment(
    order_id: UUID, body: PaymentIn, response: Response, ctx: Pay, key: RequiredIdempotencyKey
) -> PaymentOut:
    def action() -> PaymentOut:
        payment_id = service.record_payment(ctx, order_id, body)
        return next(p for p in _payments(ctx, order_id) if p.id == payment_id)

    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        operation=f"POST /purchase-orders/{order_id}/payments", body=body, model=PaymentOut, action=action,
    )  # fmt: skip


@router.post("/purchase-orders/{order_id}/payments/{payment_id}/reverse", status_code=204)
def reverse_payment(order_id: UUID, payment_id: UUID, body: ReasonIn, ctx: Pay) -> None:
    service.reverse_payment(ctx, order_id, payment_id, body.reason)


# --- Receipts ---


def _receipts(ctx: TenantContext) -> Any:
    return (
        select(Receipt, PurchaseOrder.number, Supplier.name, Shipment.number, User.full_name, Warehouse.name)
        .join(
            PurchaseOrder,
            (PurchaseOrder.tenant_id == Receipt.tenant_id) & (PurchaseOrder.id == Receipt.order_id),
        )
        .join(
            Supplier,
            (Supplier.tenant_id == PurchaseOrder.tenant_id) & (Supplier.id == PurchaseOrder.supplier_id),
        )
        .outerjoin(Shipment, (Shipment.tenant_id == Receipt.tenant_id) & (Shipment.id == Receipt.shipment_id))
        .outerjoin(
            Warehouse, (Warehouse.tenant_id == Receipt.tenant_id) & (Warehouse.id == Receipt.warehouse_id)
        )
        .join(User, User.id == Receipt.received_by)
        .where(Receipt.tenant_id == ctx.tenant_id)
    )


def _receipt_out(ctx: TenantContext, rows: Sequence[Any]) -> list[ReceiptOut]:
    items: dict[UUID, list[Any]] = {r[0].id: [] for r in rows}
    for item, variant_id in ctx.db.execute(
        select(ReceiptItem, PurchaseOrderItem.variant_id)
        .join(
            PurchaseOrderItem,
            (PurchaseOrderItem.tenant_id == ReceiptItem.tenant_id)
            & (PurchaseOrderItem.id == ReceiptItem.order_item_id),
        )
        .where(ReceiptItem.tenant_id == ctx.tenant_id, ReceiptItem.receipt_id.in_(items))
        .order_by(PurchaseOrderItem.position)
    ):
        items[item.receipt_id].append((item, variant_id))
    label = names(ctx, {v for part in items.values() for _, v in part})
    return [
        ReceiptOut(
            id=r.id, number=r.number, order_id=r.order_id, order_number=order, supplier_name=supplier,
            shipment_id=r.shipment_id, shipment_number=shipment, warehouse_id=r.warehouse_id,
            warehouse_name=warehouse, in_stock=r.warehouse_id is not None and r.voided_at is None, received_on=r.received_on, note=r.note,
            over_receipt_reason=r.over_receipt_reason, received_by_name=person, voided_at=r.voided_at,
            void_reason=r.void_reason, created_at=r.created_at,
            items=[
                ReceiptItemOut(
                    id=i.id, order_item_id=i.order_item_id, variant_id=v, product=label[v][0],
                    base_unit_code=label[v][1], received=i.received, rejected=i.rejected,
                    rejection_reason=i.rejection_reason,
                )
                for i, v in items[r.id]
            ],
        )
        for r, order, supplier, shipment, person, warehouse in rows
    ]  # fmt: skip


@router.get("/receipts")
def list_receipts(
    ctx: View, page: Paging, order_id: UUID | None = None, shipment_id: UUID | None = None
) -> Page[ReceiptOut]:
    stmt = _receipts(ctx)
    if order_id:
        stmt = stmt.where(Receipt.order_id == order_id)
    if shipment_id:
        stmt = stmt.where(Receipt.shipment_id == shipment_id)
    rows, cursor = fetch_page(ctx.db, stmt, Receipt, page)
    return Page(items=_receipt_out(ctx, rows), next_cursor=cursor)


def _receipt(ctx: TenantContext, receipt_id: UUID) -> ReceiptOut:
    return _receipt_out(ctx, ctx.db.execute(_receipts(ctx).where(Receipt.id == receipt_id)).all())[0]


@router.post("/receipts", status_code=201)
def create_receipt(
    body: ReceiptIn, response: Response, ctx: Receive, key: RequiredIdempotencyKey
) -> ReceiptOut:
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation="POST /receipts",
        body=body, model=ReceiptOut, action=lambda: _receipt(ctx, service.receive(ctx, body)),
    )  # fmt: skip


@router.post("/receipts/{receipt_id}/void")
def void_receipt(receipt_id: UUID, body: ReasonIn, ctx: Receive) -> ReceiptOut:
    service.void_receipt(ctx, receipt_id, body.reason)
    return _receipt(ctx, receipt_id)
