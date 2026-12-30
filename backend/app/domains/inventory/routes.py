from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from app.api.deps import require
from app.core import idempotency
from app.core.idempotency import IdempotencyKey, RequiredIdempotencyKey
from app.core.pagination import Page, PageParams, fetch_page, page_params
from app.domains.access.schemas import ReasonIn
from app.domains.identity.models import User
from app.domains.inventory import receiving, replenishment, reports, service
from app.domains.inventory.models import (
    Adjustment,
    AdjustmentItem,
    Bin,
    Reservation,
    ReservationLine,
    StockBatch,
    StockMovement,
    Stocktake,
    StocktakeLine,
    Transfer,
    TransferItem,
    TransferLine,
    Warehouse,
)
from app.domains.inventory.schemas import (
    AdjustmentIn,
    AdjustmentItemOut,
    AdjustmentOut,
    AgeBucket,
    BinIn,
    BinOut,
    BinPatch,
    BookIn,
    CountsIn,
    LevelOut,
    LookupOut,
    MoveIn,
    MovementOut,
    ReconciliationOut,
    ReorderOut,
    ReservationIn,
    ReservationOut,
    RuleIn,
    RuleKey,
    StockDetail,
    StocktakeIn,
    StocktakeLineIn,
    StocktakeLineOut,
    StocktakeOut,
    StocktakeRow,
    TransferIn,
    TransferItemOut,
    TransferLineOut,
    TransferOut,
    TransferReceiveIn,
    TransferRow,
    UnbookedOut,
    WarehouseIn,
    WarehouseOut,
    WarehousePatch,
)
from app.domains.purchasing.models import PurchaseOrder, PurchaseOrderItem, Receipt, ReceiptItem
from app.domains.purchasing.routes import names
from app.domains.purchasing.schemas import DecisionIn
from app.domains.tenancy.models import Branch
from app.security.authz import TenantContext

router = APIRouter(tags=["stock"])
Paging = Annotated[PageParams, Depends(page_params)]
Read = Annotated[TenantContext, require("stock:read_all")]
# People who receive goods choose a warehouse, but need not see the stock.
Places = Annotated[TenantContext, require("stock:read_all", "purchase:receive")]
Manage = Annotated[TenantContext, require("warehouse:manage")]
Move = Annotated[TenantContext, require("stock:move")]
Reserve = Annotated[TenantContext, require("stock:reserve")]
Adjust = Annotated[TenantContext, require("stock:adjust")]
Approve = Annotated[TenantContext, require("stock:approve")]


def _once[M: BaseModel](
    ctx: TenantContext, response: Response, key: str | None, operation: str, body: BaseModel, model: type[M],
    action: Any,
) -> M:  # fmt: skip
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation=operation, body=body,
        model=model, action=action,
    )  # fmt: skip


# --- Warehouses ---


def _warehouses(ctx: TenantContext, *conditions: Any) -> list[WarehouseOut]:
    rows = ctx.db.execute(
        select(Warehouse, Branch.name)
        .join(Branch, (Branch.tenant_id == Warehouse.tenant_id) & (Branch.id == Warehouse.branch_id))
        .where(Warehouse.tenant_id == ctx.tenant_id, *conditions)
        .order_by(Warehouse.is_active.desc(), Warehouse.name)
    ).all()
    bins: dict[UUID, list[BinOut]] = {w.id: [] for w, _ in rows}
    for b in ctx.db.execute(
        select(Bin).where(Bin.tenant_id == ctx.tenant_id, Bin.warehouse_id.in_(bins)).order_by(Bin.code)
    ).scalars():
        bins[b.warehouse_id].append(BinOut.model_validate(b))
    return [
        WarehouseOut(
            id=w.id, branch_id=w.branch_id, branch_name=branch, code=w.code, name=w.name, is_active=w.is_active,
            version=w.version, bins=bins[w.id],
        )
        for w, branch in rows
    ]  # fmt: skip


@router.get("/warehouses")
def list_warehouses(ctx: Places) -> list[WarehouseOut]:
    if ctx.grants.has("purchase:receive"):
        return _warehouses(ctx)
    return _warehouses(ctx, service.visible(ctx))


@router.post("/warehouses", status_code=201)
def create_warehouse(body: WarehouseIn, ctx: Manage) -> WarehouseOut:
    return _warehouses(ctx, Warehouse.id == service.create_warehouse(ctx, body))[0]


@router.patch("/warehouses/{warehouse_id}")
def update_warehouse(warehouse_id: UUID, body: WarehousePatch, ctx: Manage) -> WarehouseOut:
    service.update_warehouse(ctx, warehouse_id, body)
    return _warehouses(ctx, Warehouse.id == warehouse_id)[0]


@router.post("/warehouses/{warehouse_id}/bins", status_code=201)
def create_bin(warehouse_id: UUID, body: BinIn, ctx: Manage) -> WarehouseOut:
    service.create_bin(ctx, warehouse_id, body)
    return _warehouses(ctx, Warehouse.id == warehouse_id)[0]


@router.patch("/warehouses/{warehouse_id}/bins/{bin_id}")
def update_bin(warehouse_id: UUID, bin_id: UUID, body: BinPatch, ctx: Manage) -> WarehouseOut:
    service.set_bin_active(ctx, warehouse_id, bin_id, body.is_active)
    return _warehouses(ctx, Warehouse.id == warehouse_id)[0]


# --- Stock ---


@router.get("/stock")
def list_stock(
    ctx: Read, page: Paging, warehouse_id: UUID | None = None,
    q: Annotated[str, Query(max_length=80)] = "", include_empty: bool = False,
) -> Page[LevelOut]:  # fmt: skip
    return reports.levels(ctx, page, warehouse_id, q.strip(), include_empty)


@router.get("/stock/lookup")
def lookup(ctx: Read, code: Annotated[str, Query(min_length=1, max_length=64)]) -> LookupOut:
    return reports.lookup(ctx, code.strip())


@router.get("/stock/movements")
def list_movements(
    ctx: Read, page: Paging, variant_id: UUID | None = None, warehouse_id: UUID | None = None
) -> Page[MovementOut]:
    rows, cursor = fetch_page(ctx.db, reports.movements(ctx, variant_id, warehouse_id), StockMovement, page)
    value = reports.sees_value(ctx)
    return Page(
        items=[
            MovementOut(
                id=m.id, created_at=m.created_at, kind=m.kind, variant_id=m.variant_id, product=f"{product}, {variant}",
                base_unit_code=unit, batch_number=batch, warehouse_name=warehouse, bin_code=bin_, quantity=m.quantity,
                value=m.value if value else None, expense=m.expense if value else None,
                reference_kind=m.reference_kind, reference_id=m.reference_id, reference_number=m.reference_number,
                note=m.note, created_by_name=person,
            )
            for m, product, variant, unit, batch, warehouse, bin_, person in rows
        ],
        next_cursor=cursor,
    )  # fmt: skip


@router.get("/stock/ageing")
def stock_ageing(ctx: Read, warehouse_id: UUID | None = None) -> list[AgeBucket]:
    return reports.ageing(ctx, warehouse_id)


@router.get("/stock/reorder")
def reorder_list(ctx: Read, low_only: bool = True, variant_id: UUID | None = None) -> list[ReorderOut]:
    return reports.reorder(ctx, low_only=low_only, variant_id=variant_id)


@router.get("/stock/replenishment")
def replenishment_list(
    ctx: Annotated[TenantContext, require("requisition:create", "purchase:read_cost")],
    days: Annotated[int, Query(ge=30, le=365)] = 90,
    safety: Annotated[int, Query(ge=0, le=90)] = 14,
    cover: Annotated[int, Query(ge=7, le=180)] = 30,
) -> list[replenishment.Suggestion]:
    """What to buy next, for the whole organisation. A suggestion from recorded sales, not a forecast."""
    ctx.check("stock:read_all")
    return replenishment.suggest(ctx, days=days, safety=safety, cover=cover)


@router.put("/stock/reorder", status_code=204)
def set_reorder_level(body: RuleIn, ctx: Manage) -> None:
    service.set_rule(ctx, body)


@router.post("/stock/reorder/remove", status_code=204)
def remove_reorder_level(body: RuleKey, ctx: Manage) -> None:
    service.remove_rule(ctx, body.warehouse_id, body.variant_id)


@router.get("/stock/reconciliation")
def reconciliation(
    ctx: Annotated[TenantContext, require("warehouse:manage", "purchase:read_cost")],
) -> ReconciliationOut:
    """Adds up all movements of the organisation and compares them with the balances."""
    return reports.reconcile(ctx)


@router.get("/stock/unbooked-receipts")
def unbooked_receipts(ctx: Move) -> list[UnbookedOut]:
    """Receipts from before the first warehouse, at most 100."""
    rows = ctx.db.execute(
        select(Receipt, PurchaseOrder.number)
        .join(PurchaseOrder, (PurchaseOrder.tenant_id == Receipt.tenant_id) & (PurchaseOrder.id == Receipt.order_id))
        .where(Receipt.tenant_id == ctx.tenant_id, Receipt.warehouse_id.is_(None), Receipt.voided_at.is_(None))
        .order_by(Receipt.created_at, Receipt.id)
        .limit(100)
    ).all()  # fmt: skip
    goods: dict[UUID, list[tuple[UUID, Decimal]]] = {r.id: [] for r, _ in rows}
    for receipt_id, variant_id, quantity in ctx.db.execute(
        select(
            ReceiptItem.receipt_id, PurchaseOrderItem.variant_id, ReceiptItem.received - ReceiptItem.rejected
        )
        .join(
            PurchaseOrderItem,
            (PurchaseOrderItem.tenant_id == ReceiptItem.tenant_id)
            & (PurchaseOrderItem.id == ReceiptItem.order_item_id),
        )
        .where(ReceiptItem.tenant_id == ctx.tenant_id, ReceiptItem.receipt_id.in_(goods))
        .order_by(PurchaseOrderItem.position)
    ):
        goods[receipt_id].append((variant_id, quantity))
    label = names(ctx, {v for part in goods.values() for v, _ in part})
    return [
        UnbookedOut(
            id=r.id, number=r.number, order_id=r.order_id, order_number=order, received_on=r.received_on,
            products=[f"{label[v][0]}: {q.normalize():f} {label[v][1]}" for v, q in goods[r.id]],
        )
        for r, order in rows
    ]  # fmt: skip


@router.post("/receipts/{receipt_id}/book", status_code=204)
def book_receipt(receipt_id: UUID, body: BookIn, ctx: Move) -> None:
    service.book_receipt(ctx, receipt_id, body)


@router.post("/stock/moves", status_code=201)
def move_stock(body: MoveIn, response: Response, ctx: Move, key: RequiredIdempotencyKey) -> StockDetail:
    return _once(
        ctx, response, key, "POST /stock/moves", body, StockDetail,
        lambda: reports.detail(ctx, service.move(ctx, body)),
    )  # fmt: skip


@router.post("/stock/batches/{batch_id}/recost", status_code=204)
def recost_batch(batch_id: UUID, ctx: Annotated[TenantContext, require("landed_cost:approve")]) -> None:
    """Value goods that arrived before the exchange rate was known."""
    receiving.recost(ctx, batch_id)


@router.get("/stock/{variant_id}")
def get_stock(variant_id: UUID, ctx: Read) -> StockDetail:
    return reports.detail(ctx, variant_id)


# --- Reservations ---


def _reservations(ctx: TenantContext) -> Any:
    return (
        select(Reservation, Warehouse.name, User.full_name)
        .join(
            Warehouse, (Warehouse.tenant_id == Reservation.tenant_id) & (Warehouse.id == Reservation.warehouse_id)
        )
        .join(User, User.id == Reservation.created_by)
        .where(Reservation.tenant_id == ctx.tenant_id, service.visible(ctx))
    )  # fmt: skip


def _reservation_out(ctx: TenantContext, rows: Sequence[Any]) -> list[ReservationOut]:
    label = names(ctx, {r[0].variant_id for r in rows})
    places: dict[UUID, list[str]] = {r[0].id: [] for r in rows}
    for id_, batch, bin_, quantity in ctx.db.execute(
        select(ReservationLine.reservation_id, StockBatch.number, Bin.code, ReservationLine.quantity)
        .join(
            StockBatch,
            (StockBatch.tenant_id == ReservationLine.tenant_id) & (StockBatch.id == ReservationLine.batch_id),
        )
        .join(Bin, (Bin.tenant_id == ReservationLine.tenant_id) & (Bin.id == ReservationLine.bin_id))
        .where(ReservationLine.tenant_id == ctx.tenant_id, ReservationLine.reservation_id.in_(places))
        .order_by(StockBatch.received_on, StockBatch.number, Bin.code)
    ):
        places[id_].append(f"{quantity.normalize():f} from {bin_}, batch {batch}")
    skip = {"product", "base_unit_code", "warehouse_name", "created_by_name", "places"}
    return [
        ReservationOut(
            **{f: getattr(r, f) for f in ReservationOut.model_fields if f not in skip},
            product=label[r.variant_id][0], base_unit_code=label[r.variant_id][1], warehouse_name=warehouse,
            created_by_name=person, places=places[r.id],
        )
        for r, warehouse, person in rows
    ]  # fmt: skip


def _reservation(ctx: TenantContext, id_: UUID) -> ReservationOut:
    return _reservation_out(ctx, ctx.db.execute(_reservations(ctx).where(Reservation.id == id_)).all())[0]


@router.get("/reservations")
def list_reservations(
    ctx: Read, page: Paging, active_only: bool = True, variant_id: UUID | None = None
) -> Page[ReservationOut]:
    stmt = _reservations(ctx)
    if active_only:
        stmt = stmt.where(Reservation.status == "active")
    if variant_id:
        stmt = stmt.where(Reservation.variant_id == variant_id)
    rows, cursor = fetch_page(ctx.db, stmt, Reservation, page)
    return Page(items=_reservation_out(ctx, rows), next_cursor=cursor)


@router.post("/reservations", status_code=201)
def create_reservation(
    body: ReservationIn, response: Response, ctx: Reserve, key: RequiredIdempotencyKey
) -> ReservationOut:
    return _once(
        ctx, response, key, "POST /reservations", body, ReservationOut,
        lambda: _reservation(ctx, service.reserve(ctx, body)),
    )  # fmt: skip


@router.post("/reservations/{reservation_id}/release")
def release_reservation(
    reservation_id: UUID, body: ReasonIn,
    ctx: Annotated[TenantContext, require("stock:reserve", "stock:approve")],
) -> ReservationOut:  # fmt: skip
    service.release(ctx, reservation_id, body.reason)
    return _reservation(ctx, reservation_id)


# --- Adjustments ---


def _adjustments(ctx: TenantContext) -> Any:
    asked, decided = aliased(User), aliased(User)
    return (
        select(Adjustment, Warehouse, asked.full_name, decided.full_name)
        .join(Warehouse, (Warehouse.tenant_id == Adjustment.tenant_id) & (Warehouse.id == Adjustment.warehouse_id))
        .join(asked, asked.id == Adjustment.submitted_by)
        .outerjoin(decided, decided.id == Adjustment.decided_by)
        .where(Adjustment.tenant_id == ctx.tenant_id, service.visible(ctx))
    )  # fmt: skip


def _adjustment_out(ctx: TenantContext, rows: Sequence[Any]) -> list[AdjustmentOut]:
    items: dict[UUID, list[Any]] = {r[0].id: [] for r in rows}
    for item, batch, bin_ in ctx.db.execute(
        select(AdjustmentItem, StockBatch.number, Bin.code)
        .join(Bin, (Bin.tenant_id == AdjustmentItem.tenant_id) & (Bin.id == AdjustmentItem.bin_id))
        .outerjoin(
            StockBatch,
            (StockBatch.tenant_id == AdjustmentItem.tenant_id) & (StockBatch.id == AdjustmentItem.batch_id),
        )
        .where(AdjustmentItem.tenant_id == ctx.tenant_id, AdjustmentItem.adjustment_id.in_(items))
        .order_by(AdjustmentItem.position)
    ):
        items[item.adjustment_id].append((item, batch, bin_))
    label = names(ctx, {i.variant_id for part in items.values() for i, _, _ in part})
    value = ctx.grants.has("purchase:read_cost")
    return [
        AdjustmentOut(
            id=a.id, number=a.number, warehouse_id=a.warehouse_id, warehouse_name=w.name, kind=a.kind, reason=a.reason,
            status=a.status, submitted_by_name=asked, is_mine=a.submitted_by == ctx.user_id,
            can_decide=a.status == "submitted" and a.submitted_by != ctx.user_id
            and ctx.grants.has("stock:approve", w.branch_id),
            created_at=a.created_at, decided_by_name=decided, decision_note=a.decision_note,
            items=[
                AdjustmentItemOut(
                    variant_id=i.variant_id, product=label[i.variant_id][0], base_unit_code=label[i.variant_id][1],
                    batch_number=batch, bin_code=bin_, quantity=i.quantity,
                    unit_cost=i.unit_cost if value else None,
                )
                for i, batch, bin_ in items[a.id]
            ],
        )
        for a, w, asked, decided in rows
    ]  # fmt: skip


def _adjustment(ctx: TenantContext, id_: UUID) -> AdjustmentOut:
    return _adjustment_out(ctx, ctx.db.execute(_adjustments(ctx).where(Adjustment.id == id_)).all())[0]


@router.get("/stock-adjustments")
def list_adjustments(ctx: Read, page: Paging, open_only: bool = False) -> Page[AdjustmentOut]:
    stmt = _adjustments(ctx)
    if open_only:
        stmt = stmt.where(Adjustment.status == "submitted")
    rows, cursor = fetch_page(ctx.db, stmt, Adjustment, page)
    return Page(items=_adjustment_out(ctx, rows), next_cursor=cursor)


@router.post("/stock-adjustments", status_code=201)
def submit_adjustment(
    body: AdjustmentIn, response: Response, ctx: Adjust, key: RequiredIdempotencyKey
) -> AdjustmentOut:
    """Nothing changes until somebody else approves."""
    return _once(
        ctx, response, key, "POST /stock-adjustments", body, AdjustmentOut,
        lambda: _adjustment(ctx, service.submit_adjustment(ctx, body)),
    )  # fmt: skip


@router.post("/stock-adjustments/{adjustment_id}/approve")
def approve_adjustment(adjustment_id: UUID, ctx: Approve, body: DecisionIn | None = None) -> AdjustmentOut:
    service.decide_adjustment(ctx, adjustment_id, approve=True, note=body.note if body else "")
    return _adjustment(ctx, adjustment_id)


@router.post("/stock-adjustments/{adjustment_id}/reject")
def reject_adjustment(adjustment_id: UUID, body: ReasonIn, ctx: Approve) -> AdjustmentOut:
    service.decide_adjustment(ctx, adjustment_id, approve=False, note=body.reason)
    return _adjustment(ctx, adjustment_id)


@router.post("/stock-adjustments/{adjustment_id}/cancel")
def cancel_adjustment(adjustment_id: UUID, ctx: Adjust) -> AdjustmentOut:
    service.cancel_adjustment(ctx, adjustment_id)
    return _adjustment(ctx, adjustment_id)


# --- Transfers ---


def _transfers(ctx: TenantContext) -> Any:
    source, target = aliased(Warehouse), aliased(Warehouse)
    stmt = (
        select(Transfer, source.name, target.name)
        .join(source, (source.tenant_id == Transfer.tenant_id) & (source.id == Transfer.from_warehouse_id))
        .join(target, (target.tenant_id == Transfer.tenant_id) & (target.id == Transfer.to_warehouse_id))
        .where(Transfer.tenant_id == ctx.tenant_id)
    )
    if not service.sees_everything(ctx):
        mine = service.warehouse_ids(ctx)
        stmt = stmt.where(or_(Transfer.from_warehouse_id.in_(mine), Transfer.to_warehouse_id.in_(mine)))
    return stmt


def _row(row: Any) -> dict[str, Any]:
    t, source, target = row
    return {
        "id": t.id, "number": t.number, "status": t.status, "from_warehouse_id": t.from_warehouse_id,
        "from_name": source, "to_warehouse_id": t.to_warehouse_id, "to_name": target, "created_at": t.created_at,
        "sent_at": t.sent_at,
    }  # fmt: skip


@router.get("/transfers")
def list_transfers(
    ctx: Read, page: Paging, status: Literal["requested", "in_transit", "received", "cancelled"] | None = None
) -> Page[TransferRow]:
    stmt = _transfers(ctx)
    if status:
        stmt = stmt.where(Transfer.status == status)
    rows, cursor = fetch_page(ctx.db, stmt, Transfer, page)
    return Page(items=[TransferRow(**_row(r)) for r in rows], next_cursor=cursor)


def _people(ctx: TenantContext, ids: set[UUID | None]) -> dict[UUID | None, str]:
    return {i: n for i, n in ctx.db.execute(select(User.id, User.full_name).where(User.id.in_(ids - {None})))}


def _transfer(ctx: TenantContext, transfer_id: UUID) -> TransferOut:
    t = service.get_transfer(ctx, transfer_id)
    head = ctx.db.execute(_transfers(ctx).where(Transfer.id == t.id)).one()
    lines = list(
        ctx.db.execute(
            select(TransferLine).where(
                TransferLine.tenant_id == ctx.tenant_id, TransferLine.transfer_id == t.id
            )
        ).scalars()
    )
    items = ctx.db.execute(
        select(TransferItem, StockBatch.number)
        .join(
            StockBatch,
            (StockBatch.tenant_id == TransferItem.tenant_id) & (StockBatch.id == TransferItem.batch_id),
        )
        .where(TransferItem.tenant_id == ctx.tenant_id, TransferItem.transfer_id == t.id)
        .order_by(StockBatch.number)
    ).all()
    label = names(ctx, {i.variant_id for i in lines})
    who = _people(ctx, {t.requested_by, t.sent_by, t.received_by})
    away = t.status == "in_transit"
    approver = any(service.may(ctx, "stock:approve", w) for w in (t.from_warehouse_id, t.to_warehouse_id))
    return TransferOut(
        **_row(head), note=t.note, requested_by_name=who[t.requested_by], sent_by_name=who.get(t.sent_by),
        received_by_name=who.get(t.received_by), loss_reason=t.loss_reason,
        can_send=t.status == "requested" and service.may(ctx, "stock:move", t.from_warehouse_id),
        can_receive=away and service.may(ctx, "stock:move", t.to_warehouse_id),
        can_write_off=away and approver and ctx.user_id not in (t.sent_by, t.received_by),
        lines=[
            TransferLineOut(
                variant_id=i.variant_id, product=label[i.variant_id][0], base_unit_code=label[i.variant_id][1],
                quantity=i.quantity,
            )
            for i in lines
        ],
        items=[
            TransferItemOut(
                id=i.id, variant_id=i.variant_id, product=label[i.variant_id][0],
                base_unit_code=label[i.variant_id][1], batch_number=batch, sent=i.sent, received=i.received,
                lost=i.lost, open=i.sent - i.received - i.lost,
            )
            for i, batch in items
        ],
    )  # fmt: skip


@router.post("/transfers", status_code=201)
def request_transfer(
    body: TransferIn, response: Response, ctx: Move, key: IdempotencyKey = None
) -> TransferOut:
    return _once(
        ctx, response, key, "POST /transfers", body, TransferOut,
        lambda: _transfer(ctx, service.request_transfer(ctx, body)),
    )  # fmt: skip


@router.get("/transfers/{transfer_id}")
def get_transfer(transfer_id: UUID, ctx: Read) -> TransferOut:
    return _transfer(ctx, transfer_id)


@router.post("/transfers/{transfer_id}/send")
def send_transfer(transfer_id: UUID, ctx: Move) -> TransferOut:
    """Takes the goods out of the first warehouse, oldest batches first. They are then in transit."""
    service.send_transfer(ctx, transfer_id)
    return _transfer(ctx, transfer_id)


@router.post("/transfers/{transfer_id}/receive")
def receive_transfer(
    transfer_id: UUID, body: TransferReceiveIn, response: Response, ctx: Move, key: RequiredIdempotencyKey
) -> TransferOut:
    def action() -> TransferOut:
        service.receive_transfer(ctx, transfer_id, body)
        return _transfer(ctx, transfer_id)

    return _once(ctx, response, key, f"POST /transfers/{transfer_id}/receive", body, TransferOut, action)


@router.post("/transfers/{transfer_id}/write-off")
def write_off_transfer(transfer_id: UUID, body: ReasonIn, ctx: Approve) -> TransferOut:
    """The part that never arrived is lost."""
    service.write_off_transfer(ctx, transfer_id, body.reason)
    return _transfer(ctx, transfer_id)


@router.post("/transfers/{transfer_id}/cancel")
def cancel_transfer(transfer_id: UUID, body: ReasonIn, ctx: Move) -> TransferOut:
    service.cancel_transfer(ctx, transfer_id, body.reason)
    return _transfer(ctx, transfer_id)


# --- Counts ---


def _stocktakes(ctx: TenantContext) -> Any:
    lines = (
        select(
            StocktakeLine.stocktake_id, func.count().label("lines"),
            func.count(StocktakeLine.counted).label("counted"),
        )
        .where(StocktakeLine.tenant_id == ctx.tenant_id)
        .group_by(StocktakeLine.stocktake_id)
        .subquery()
    )  # fmt: skip
    return (
        select(Stocktake, Warehouse, User.full_name, lines.c.lines, lines.c.counted)
        .join(Warehouse, (Warehouse.tenant_id == Stocktake.tenant_id) & (Warehouse.id == Stocktake.warehouse_id))
        .join(User, User.id == Stocktake.created_by)
        .join(lines, lines.c.stocktake_id == Stocktake.id)
        .where(Stocktake.tenant_id == ctx.tenant_id, service.visible(ctx))
    )  # fmt: skip


def _count_row(row: Any) -> dict[str, Any]:
    s, warehouse, person, lines, counted = row
    return {
        "id": s.id, "number": s.number, "warehouse_id": s.warehouse_id, "warehouse_name": warehouse.name,
        "status": s.status, "created_by_name": person, "created_at": s.created_at, "lines": lines, "counted": counted,
    }  # fmt: skip


@router.get("/stocktakes")
def list_stocktakes(ctx: Read, page: Paging) -> Page[StocktakeRow]:
    rows, cursor = fetch_page(ctx.db, _stocktakes(ctx), Stocktake, page)
    return Page(items=[StocktakeRow(**_count_row(r)) for r in rows], next_cursor=cursor)


def _stocktake(ctx: TenantContext, stocktake_id: UUID) -> StocktakeOut:
    s = service.get_stocktake(ctx, stocktake_id)
    row = ctx.db.execute(_stocktakes(ctx).where(Stocktake.id == s.id)).one()
    lines = ctx.db.execute(
        select(StocktakeLine, StockBatch.number, StockBatch.lot, Bin.code)
        .join(
            StockBatch,
            (StockBatch.tenant_id == StocktakeLine.tenant_id) & (StockBatch.id == StocktakeLine.batch_id),
        )
        .join(Bin, (Bin.tenant_id == StocktakeLine.tenant_id) & (Bin.id == StocktakeLine.bin_id))
        .where(StocktakeLine.tenant_id == ctx.tenant_id, StocktakeLine.stocktake_id == s.id)
        .order_by(Bin.code, StocktakeLine.variant_id, StockBatch.received_on, StocktakeLine.id)
    ).all()
    label = names(ctx, {i.variant_id for i, *_ in lines})
    counters = {i.counted_by for i, *_ in lines}
    who = _people(ctx, {*counters, s.submitted_by, s.decided_by})
    blind = s.status == "counting"
    return StocktakeOut(
        **_count_row(row), note=s.note, submitted_by_name=who.get(s.submitted_by),
        decided_by_name=who.get(s.decided_by), decision_note=s.decision_note,
        can_decide=s.status == "submitted" and ctx.user_id not in {*counters, s.submitted_by}
        and ctx.grants.has("stock:approve", row[1].branch_id),
        items=[
            StocktakeLineOut(
                id=i.id, variant_id=i.variant_id, product=label[i.variant_id][0], sku=label[i.variant_id][2],
                base_unit_code=label[i.variant_id][1], batch_number=batch, lot=lot, bin_code=bin_, counted=i.counted,
                counted_by_name=who.get(i.counted_by), expected=None if blind else i.expected,
                difference=None if blind or i.counted is None or i.expected is None else i.counted - i.expected,
            )
            for i, batch, lot, bin_ in lines
        ],
    )  # fmt: skip


@router.post("/stocktakes", status_code=201)
def start_stocktake(body: StocktakeIn, ctx: Adjust) -> StocktakeOut:
    return _stocktake(ctx, service.start_stocktake(ctx, body))


@router.get("/stocktakes/{stocktake_id}")
def get_stocktake(stocktake_id: UUID, ctx: Read) -> StocktakeOut:
    return _stocktake(ctx, stocktake_id)


@router.put("/stocktakes/{stocktake_id}/counts")
def enter_counts(stocktake_id: UUID, body: CountsIn, ctx: Adjust) -> StocktakeOut:
    service.count(ctx, stocktake_id, body)
    return _stocktake(ctx, stocktake_id)


@router.post("/stocktakes/{stocktake_id}/lines", status_code=201)
def add_stocktake_line(stocktake_id: UUID, body: StocktakeLineIn, ctx: Adjust) -> StocktakeOut:
    """Goods found in a bin where the books have none of that batch."""
    service.add_stocktake_line(ctx, stocktake_id, body)
    return _stocktake(ctx, stocktake_id)


@router.post("/stocktakes/{stocktake_id}/submit")
def submit_stocktake(stocktake_id: UUID, ctx: Adjust) -> StocktakeOut:
    service.submit_stocktake(ctx, stocktake_id)
    return _stocktake(ctx, stocktake_id)


@router.post("/stocktakes/{stocktake_id}/approve")
def approve_stocktake(stocktake_id: UUID, ctx: Approve, body: DecisionIn | None = None) -> StocktakeOut:
    """Books the differences. Movements since the count stay as they are."""
    service.decide_stocktake(ctx, stocktake_id, approve=True, note=body.note if body else "")
    return _stocktake(ctx, stocktake_id)


@router.post("/stocktakes/{stocktake_id}/return")
def return_stocktake(stocktake_id: UUID, body: ReasonIn, ctx: Approve) -> StocktakeOut:
    service.decide_stocktake(ctx, stocktake_id, approve=False, note=body.reason)
    return _stocktake(ctx, stocktake_id)


@router.post("/stocktakes/{stocktake_id}/cancel")
def cancel_stocktake(stocktake_id: UUID, body: ReasonIn, ctx: Approve) -> StocktakeOut:
    service.cancel_stocktake(ctx, stocktake_id, body.reason)
    return _stocktake(ctx, stocktake_id)
