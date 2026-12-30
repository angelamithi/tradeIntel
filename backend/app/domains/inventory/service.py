"""Warehouses, and what people do with stock. All changes of stock go through `ledger.Ledger`.

Lock order: the document (transfer, count, adjustment, reservation) first, then the stock items.
Whoever may see a warehouse is decided by its branch, see `visible`.
"""

from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, PermissionDenied, Unprocessable
from app.domains.audit import service as audit
from app.domains.catalogue.models import Product, Variant
from app.domains.customers import service as customers
from app.domains.inventory import receiving
from app.domains.inventory.ledger import ZERO, Ledger, money
from app.domains.inventory.models import (
    Adjustment,
    AdjustmentItem,
    Bin,
    ReorderRule,
    Reservation,
    ReservationLine,
    StockBalance,
    StockBatch,
    StockItem,
    Stocktake,
    StocktakeLine,
    Transfer,
    TransferItem,
    TransferLine,
    Warehouse,
)
from app.domains.inventory.schemas import (
    AdjustmentIn,
    BinIn,
    BookIn,
    CountsIn,
    MoveIn,
    ReservationIn,
    RuleIn,
    StocktakeIn,
    StocktakeLineIn,
    TransferIn,
    TransferReceiveIn,
    WarehouseIn,
    WarehousePatch,
)
from app.domains.purchasing import service as purchasing
from app.domains.purchasing.models import Receipt
from app.domains.sourcing.service import today
from app.domains.tenancy.models import Branch, Tenant
from app.domains.tenancy.service import apply_changes
from app.security.authz import TenantContext

MAX_COUNT_LINES = 2000


def _now() -> datetime:
    return datetime.now(UTC)


def _audit(
    ctx: TenantContext, action: str, kind: str, id_: UUID, changes: dict[str, Any], reason: str | None = None
) -> None:
    """No values: whoever reads the trail may not be allowed to see costs."""
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, action, target=(kind, id_), changes=changes, reason=reason or None
    )


# --- Warehouses -----------------------------------------------------------------------------------------


def visible(ctx: TenantContext, permission: str = "stock:read_all") -> ColumnElement[bool]:
    """Condition on Warehouse. A role limited to a branch covers the warehouses of that branch."""
    branches = ctx.grants.branch_filter(permission)
    own = Warehouse.tenant_id == ctx.tenant_id
    return own if branches is None else and_(own, Warehouse.branch_id.in_(branches))


def warehouse_ids(ctx: TenantContext, permission: str = "stock:read_all") -> Any:
    return select(Warehouse.id).where(visible(ctx, permission))


def sees_everything(ctx: TenantContext) -> bool:
    return ctx.grants.has("stock:read_all")


def get_warehouse(
    ctx: TenantContext, warehouse_id: UUID, permission: str | None = None, *, active: bool = True
) -> Warehouse:
    row = ctx.db.execute(
        select(Warehouse).where(visible(ctx), Warehouse.id == warehouse_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Warehouse not found", code="warehouse_not_found")
    if permission:
        ctx.check(permission, row.branch_id)
    if active and not row.is_active:
        raise Conflict("This warehouse is closed", code="warehouse_closed")
    return row


def create_warehouse(ctx: TenantContext, body: WarehouseIn) -> UUID:
    branch = ctx.db.execute(
        select(Branch).where(Branch.tenant_id == ctx.tenant_id, Branch.id == body.branch_id)
    ).scalar_one_or_none()
    if branch is None:
        raise NotFound("Branch not found", code="branch_not_found")
    taken = select(Warehouse.id).where(Warehouse.tenant_id == ctx.tenant_id, Warehouse.code == body.code)
    if ctx.db.execute(taken).first():
        raise Conflict("A warehouse with this code already exists", code="duplicate_code")
    row = Warehouse(id=uuid4(), tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(row)
    ctx.db.flush()
    for code, hold in (("MAIN", False), ("HOLD", True)):
        ctx.db.add(Bin(id=uuid4(), tenant_id=ctx.tenant_id, warehouse_id=row.id, code=code, is_hold=hold))
    ctx.db.flush()
    _audit(ctx, "warehouse.created", "warehouse", row.id, {"code": row.code, "name": row.name})
    return row.id


def _lock_warehouse(ctx: TenantContext, warehouse_id: UUID) -> Warehouse:
    row = ctx.db.execute(
        select(Warehouse)
        .where(Warehouse.tenant_id == ctx.tenant_id, Warehouse.id == warehouse_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Warehouse not found", code="warehouse_not_found")
    return row


def _pause_postings(ctx: TenantContext) -> None:
    """Waits for running postings and holds new ones back. They look again whether the place is open."""
    ctx.db.execute(select(Tenant.id).where(Tenant.id == ctx.tenant_id).with_for_update())


def update_warehouse(ctx: TenantContext, warehouse_id: UUID, body: WarehousePatch) -> None:
    row = _lock_warehouse(ctx, warehouse_id)
    if row.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    if body.is_active is False and row.is_active:
        _pause_postings(ctx)
        full = select(StockBalance.bin_id).where(
            StockBalance.tenant_id == ctx.tenant_id,
            StockBalance.warehouse_id == row.id,
            StockBalance.on_hand > 0,
        )
        coming = select(Transfer.id).where(
            Transfer.tenant_id == ctx.tenant_id,
            or_(Transfer.to_warehouse_id == row.id, Transfer.from_warehouse_id == row.id),
            Transfer.status.in_(("requested", "in_transit")),
        )
        if ctx.db.execute(full.limit(1)).first() or ctx.db.execute(coming.limit(1)).first():
            raise Conflict(
                "There are still goods here, or a transfer is open. Finish that first",
                code="warehouse_in_use",
            )
    diff = apply_changes(row, body.model_dump(exclude_unset=True, exclude={"version"}))
    if diff:
        row.version += 1
        ctx.db.flush()
        _audit(ctx, "warehouse.updated", "warehouse", row.id, diff)


def get_bin(ctx: TenantContext, warehouse_id: UUID, bin_id: UUID) -> Bin:
    row = ctx.db.execute(
        select(Bin).where(Bin.tenant_id == ctx.tenant_id, Bin.warehouse_id == warehouse_id, Bin.id == bin_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Bin not found", code="bin_not_found")
    return row


def _open_bin(ctx: TenantContext, warehouse_id: UUID, bin_id: UUID) -> Bin:
    row = get_bin(ctx, warehouse_id, bin_id)
    if not row.is_active:
        raise Conflict("This bin is closed", code="bin_closed")
    return row


def create_bin(ctx: TenantContext, warehouse_id: UUID, body: BinIn) -> None:
    _lock_warehouse(ctx, warehouse_id)
    taken = select(Bin.id).where(
        Bin.tenant_id == ctx.tenant_id, Bin.warehouse_id == warehouse_id, Bin.code == body.code
    )
    if ctx.db.execute(taken).first():
        raise Conflict("A bin with this code already exists here", code="duplicate_code")
    ctx.db.add(Bin(id=uuid4(), tenant_id=ctx.tenant_id, warehouse_id=warehouse_id, **body.model_dump()))
    ctx.db.flush()
    _audit(ctx, "bin.created", "warehouse", warehouse_id, body.model_dump())


def set_bin_active(ctx: TenantContext, warehouse_id: UUID, bin_id: UUID, active: bool) -> None:
    _lock_warehouse(ctx, warehouse_id)
    row = get_bin(ctx, warehouse_id, bin_id)
    if not active:
        _pause_postings(ctx)
        full = select(StockBalance.bin_id).where(
            StockBalance.tenant_id == ctx.tenant_id, StockBalance.bin_id == row.id, StockBalance.on_hand > 0
        )
        if ctx.db.execute(full.limit(1)).first():
            raise Conflict("Empty the bin first", code="bin_in_use")
        others = select(Bin.id).where(
            Bin.tenant_id == ctx.tenant_id, Bin.warehouse_id == warehouse_id, Bin.is_hold == row.is_hold,
            Bin.is_active, Bin.id != row.id,
        )  # fmt: skip
        if not ctx.db.execute(others).first():
            raise Conflict("A warehouse needs one normal bin and one hold bin", code="last_bin")
    row.is_active = active
    ctx.db.flush()
    _audit(ctx, "bin.updated", "warehouse", warehouse_id, {"code": row.code, "is_active": active})


# --- Moving inside a warehouse, and old receipts --------------------------------------------------------


def _batch(ctx: TenantContext, batch_id: UUID) -> StockBatch:
    row = ctx.db.execute(
        select(StockBatch).where(StockBatch.tenant_id == ctx.tenant_id, StockBatch.id == batch_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Batch not found", code="batch_not_found")
    return row


def move(ctx: TenantContext, body: MoveIn) -> UUID:
    """Between bins of one warehouse. Taking goods off hold is a quality decision."""
    warehouse_id = ctx.db.execute(
        select(Bin.warehouse_id).where(Bin.tenant_id == ctx.tenant_id, Bin.id == body.from_bin_id)
    ).scalar_one_or_none()
    if warehouse_id is None:
        raise NotFound("Bin not found", code="bin_not_found")
    warehouse = get_warehouse(ctx, warehouse_id, "stock:move")
    source = get_bin(ctx, warehouse.id, body.from_bin_id)
    target = _open_bin(ctx, warehouse.id, body.to_bin_id)
    if source.is_hold and not target.is_hold:
        ctx.check("quality:record")
    batch = _batch(ctx, body.batch_id)
    ledger = Ledger(
        ctx,
        [batch.variant_id],
        kind="move",
        reference=("warehouse", warehouse.id, warehouse.code),
        note=body.note,
    )
    ledger.shift(ledger.batch(batch.id), source, target, body.quantity)
    _audit(
        ctx, "stock.moved", "stock_batch", batch.id,
        {"from": source.code, "to": target.code, "quantity": str(body.quantity)}, body.note,
    )  # fmt: skip
    return batch.variant_id


def book_receipt(ctx: TenantContext, receipt_id: UUID, body: BookIn) -> None:
    """For receipts from before the first warehouse was created."""
    found = ctx.db.execute(
        select(Receipt.order_id, Receipt.shipment_id).where(
            Receipt.tenant_id == ctx.tenant_id, Receipt.id == receipt_id
        )
    ).one_or_none()
    if found is None:
        raise NotFound("Receipt not found", code="receipt_not_found")
    warehouse = get_warehouse(ctx, body.warehouse_id, "stock:move")
    purchasing.lock_for_receipt(ctx, found.shipment_id, found.order_id)
    row = ctx.db.execute(
        select(Receipt)
        .where(Receipt.tenant_id == ctx.tenant_id, Receipt.id == receipt_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    if row.voided_at or row.warehouse_id:
        raise Conflict("This receipt is voided or already in stock", code="invalid_transition")
    items = purchasing.order_items(ctx, [row.order_id])
    receiving.book(ctx, row, warehouse, {i.id: receiving.Labels(body.hold) for i in items})
    _audit(
        ctx, "goods_receipt.booked", "goods_receipt", row.id,
        {"number": row.number, "warehouse": warehouse.code},
    )  # fmt: skip


# --- Reservations ---------------------------------------------------------------------------------------


def _pick(
    ctx: TenantContext, warehouse_id: UUID, variant_id: UUID, quantity: Decimal, *, partial: bool = False
) -> list[Any]:
    """(balance, batch, bin, quantity) to take, soonest expiry first, then oldest. Call with the stock locked."""
    rows = ctx.db.execute(
        select(StockBalance, StockBatch, Bin)
        .join(
            StockBatch,
            (StockBatch.tenant_id == StockBalance.tenant_id) & (StockBatch.id == StockBalance.batch_id),
        )
        .join(Bin, (Bin.tenant_id == StockBalance.tenant_id) & (Bin.id == StockBalance.bin_id))
        .where(
            StockBalance.tenant_id == ctx.tenant_id,
            StockBalance.warehouse_id == warehouse_id,
            StockBalance.variant_id == variant_id,
            StockBalance.on_hand > StockBalance.reserved,
            Bin.is_hold.is_(False),
            func.coalesce(StockBatch.expires_on, today(ctx)) >= today(ctx),
        )
        .order_by(
            StockBatch.expires_on.nulls_last(), StockBatch.received_on, StockBatch.created_at, StockBatch.id, Bin.code
        )
        .execution_options(populate_existing=True)
    ).all()  # fmt: skip
    free = sum((b.on_hand - b.reserved for b, _, _ in rows), ZERO)
    if free < quantity and not partial:
        raise Conflict(
            f"Only {free.normalize():f} are available", code="not_enough_stock",
            extra={"available": str(free), "variant_id": str(variant_id)},
        )  # fmt: skip
    out = []
    for balance, batch, bin_ in rows:
        take = min(quantity, balance.on_hand - balance.reserved)
        out.append((balance, batch, bin_, take))
        quantity -= take
        if not quantity:
            break
    return out


def hold(
    ctx: TenantContext, warehouse_id: UUID, variant_id: UUID, quantity: Decimal
) -> list[tuple[UUID, UUID, Decimal]]:
    """Reserve up to `quantity` for an order: (batch, bin, quantity). Call with the stock locked."""
    out = []
    for balance, batch, bin_, take in _pick(ctx, warehouse_id, variant_id, quantity, partial=True):
        balance.reserved += take
        out.append((batch.id, bin_.id, take))
    ctx.db.flush()
    return out


def unhold(ctx: TenantContext, batch_id: UUID, bin_id: UUID, quantity: Decimal) -> None:
    """End what `hold` reserved. Call with the stock locked."""
    ctx.db.execute(
        update(StockBalance)
        .where(
            StockBalance.tenant_id == ctx.tenant_id,
            StockBalance.batch_id == batch_id,
            StockBalance.bin_id == bin_id,
        )
        .values(reserved=StockBalance.reserved - quantity)
        .execution_options(synchronize_session=False)
    )


def _known_variant(ctx: TenantContext, variant_id: UUID) -> None:
    stmt = select(Variant.id).where(Variant.tenant_id == ctx.tenant_id, Variant.id == variant_id)
    if not ctx.db.execute(stmt).first():
        raise NotFound("Product not found", code="unknown_product")


def reserve(ctx: TenantContext, body: ReservationIn) -> UUID:
    warehouse = get_warehouse(ctx, body.warehouse_id, "stock:reserve")
    _known_variant(ctx, body.variant_id)
    if body.expires_on < today(ctx):
        raise Unprocessable("The date is in the past", code="past_date")
    if body.customer_id:
        customers.get_customer(ctx, body.customer_id)
    number = purchasing.next_number(ctx, "RES")
    row = Reservation(
        id=uuid4(), tenant_id=ctx.tenant_id, number=number, status="active", created_by=ctx.user_id,
        **body.model_dump(),
    )  # fmt: skip
    Ledger(ctx, [body.variant_id], kind="reserve", reference=("reservation", row.id, number))  # For its locks
    picked = _pick(ctx, warehouse.id, body.variant_id, body.quantity)
    ctx.db.add(row)
    ctx.db.flush()
    for balance, batch, bin_, quantity in picked:
        balance.reserved += quantity
        ctx.db.add(
            ReservationLine(
                tenant_id=ctx.tenant_id, reservation_id=row.id, batch_id=batch.id, bin_id=bin_.id, quantity=quantity
            )
        )  # fmt: skip
    ctx.db.flush()
    _audit(
        ctx,
        "reservation.created",
        "reservation",
        row.id,
        {"number": number, "quantity": str(body.quantity)},
        body.note,
    )
    return row.id


def _give_back(db: Session, tenant_id: UUID, row: Reservation, status: str, reason: str | None) -> None:
    """Call with the stock item of the product locked."""
    for line in db.execute(
        select(ReservationLine).where(
            ReservationLine.tenant_id == tenant_id, ReservationLine.reservation_id == row.id
        )
    ).scalars():
        db.execute(
            update(StockBalance)
            .where(
                StockBalance.tenant_id == tenant_id,
                StockBalance.batch_id == line.batch_id,
                StockBalance.bin_id == line.bin_id,
            )
            .values(reserved=StockBalance.reserved - line.quantity)
        )
    row.status, row.close_reason, row.closed_at = status, reason, _now()
    db.flush()


def release(ctx: TenantContext, reservation_id: UUID, reason: str) -> None:
    row = ctx.db.execute(
        select(Reservation)
        .where(
            Reservation.tenant_id == ctx.tenant_id,
            Reservation.id == reservation_id,
            Reservation.warehouse_id.in_(warehouse_ids(ctx)),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Reservation not found", code="reservation_not_found")
    warehouse = get_warehouse(ctx, row.warehouse_id, active=False)
    if row.created_by == ctx.user_id:
        ctx.check("stock:reserve", warehouse.branch_id)
    else:
        ctx.check("stock:approve", warehouse.branch_id)  # Goods promised by somebody else
    if row.status != "active":
        raise Conflict(f"This reservation is already {row.status}", code="invalid_transition")
    Ledger(ctx, [row.variant_id], kind="release", reference=("reservation", row.id, row.number))
    _give_back(ctx.db, ctx.tenant_id, row, "released", reason)
    _audit(ctx, "reservation.released", "reservation", row.id, {"number": row.number}, reason)


def expire_reservations(db: Session, tenant_id: UUID, day: date, limit: int = 200) -> int:
    """Run by the worker in the tenant's own context. Skips what somebody is working on; the next run takes it."""
    rows = list(
        db.execute(
            select(Reservation)
            .where(
                Reservation.tenant_id == tenant_id,
                Reservation.status == "active",
                Reservation.expires_on < day,
            )
            .order_by(Reservation.variant_id, Reservation.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).scalars()
    )
    db.execute(
        select(StockItem.variant_id)
        .where(StockItem.tenant_id == tenant_id, StockItem.variant_id.in_({r.variant_id for r in rows}))
        .order_by(StockItem.variant_id)
        .with_for_update()
    ).all()
    for row in rows:
        _give_back(db, tenant_id, row, "expired", None)
        audit.record(
            db,
            tenant_id,
            None,
            "reservation.expired",
            target=("reservation", row.id),
            changes={"number": row.number},
            actor_type="system",
        )
    return len(rows)


# --- Adjustments ----------------------------------------------------------------------------------------


def submit_adjustment(ctx: TenantContext, body: AdjustmentIn) -> UUID:
    warehouse = get_warehouse(ctx, body.warehouse_id, "stock:adjust")
    if body.kind == "opening":
        ctx.check("purchase:read_cost")  # It states what goods cost
        for i in body.items:
            _known_variant(ctx, cast(UUID, i.variant_id))
    row = Adjustment(
        id=uuid4(), tenant_id=ctx.tenant_id, number=purchasing.next_number(ctx, "ADJ"), warehouse_id=warehouse.id,
        kind=body.kind, reason=body.reason, status="submitted", submitted_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    for position, i in enumerate(body.items, 1):
        get_bin(ctx, warehouse.id, i.bin_id)
        variant_id = i.variant_id or _batch(ctx, cast(UUID, i.batch_id)).variant_id
        ctx.db.add(
            AdjustmentItem(
                id=uuid4(), tenant_id=ctx.tenant_id, adjustment_id=row.id, position=position, variant_id=variant_id,
                batch_id=i.batch_id, warehouse_id=warehouse.id, bin_id=i.bin_id, quantity=i.quantity,
                unit_cost=i.unit_cost, lot=i.lot, expires_on=i.expires_on,
            )
        )  # fmt: skip
    ctx.db.flush()
    _audit(
        ctx, "stock_adjustment.submitted", "stock_adjustment", row.id, {"number": row.number, "kind": row.kind},
        body.reason,
    )  # fmt: skip
    return row.id


def _adjustment(ctx: TenantContext, adjustment_id: UUID) -> Adjustment:
    row = ctx.db.execute(
        select(Adjustment)
        .where(
            Adjustment.tenant_id == ctx.tenant_id,
            Adjustment.id == adjustment_id,
            Adjustment.warehouse_id.in_(warehouse_ids(ctx)),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Adjustment not found", code="adjustment_not_found")
    if row.status != "submitted":
        raise Conflict(f"This adjustment is already {row.status}", code="invalid_transition")
    return row


def _not_own(ctx: TenantContext, people: Iterable[UUID | None], message: str) -> None:
    if ctx.user_id in people:
        raise PermissionDenied(message, code="self_approval", permission="stock:approve")


def decide_adjustment(ctx: TenantContext, adjustment_id: UUID, *, approve: bool, note: str) -> None:
    row = _adjustment(ctx, adjustment_id)
    warehouse = get_warehouse(ctx, row.warehouse_id, "stock:approve")
    _not_own(ctx, [row.submitted_by], "Someone else has to decide on your adjustment")
    if approve:
        items = list(
            ctx.db.execute(
                select(AdjustmentItem)
                .where(AdjustmentItem.tenant_id == ctx.tenant_id, AdjustmentItem.adjustment_id == row.id)
                .order_by(AdjustmentItem.position)
            ).scalars()
        )
        ledger = Ledger(
            ctx, [i.variant_id for i in items], kind=row.kind, reference=("stock_adjustment", row.id, row.number),
            note=row.reason,
        )  # fmt: skip
        for i in items:
            bin_ = get_bin(ctx, warehouse.id, i.bin_id)
            if i.batch_id is None:
                ledger.receive(
                    variant_id=i.variant_id, number=f"{row.number}-{i.position}", bin_=bin_, quantity=i.quantity,
                    value=money(i.quantity * (i.unit_cost or ZERO)), cost_status="final", received_on=today(ctx), lot=i.lot,
                    expires_on=i.expires_on,
                )  # fmt: skip
            elif row.kind == "found":
                ledger.found(ledger.batch(i.batch_id), bin_, i.quantity)
            else:
                ledger.issue(ledger.batch(i.batch_id), bin_, i.quantity)
    row.status = "approved" if approve else "rejected"
    row.decided_by, row.decided_at, row.decision_note = ctx.user_id, _now(), note or None
    ctx.db.flush()
    _audit(ctx, f"stock_adjustment.{row.status}", "stock_adjustment", row.id, {"number": row.number}, note)


def cancel_adjustment(ctx: TenantContext, adjustment_id: UUID) -> None:
    row = _adjustment(ctx, adjustment_id)
    if row.submitted_by != ctx.user_id:
        raise PermissionDenied("Only the person who submitted it can withdraw it", permission="stock:adjust")
    row.status = "cancelled"
    ctx.db.flush()
    _audit(ctx, "stock_adjustment.cancelled", "stock_adjustment", row.id, {"number": row.number})


# --- Transfers ------------------------------------------------------------------------------------------


def get_transfer(ctx: TenantContext, transfer_id: UUID, *, lock: bool = False) -> Transfer:
    mine = warehouse_ids(ctx)
    stmt = select(Transfer).where(
        Transfer.tenant_id == ctx.tenant_id,
        Transfer.id == transfer_id,
        or_(Transfer.from_warehouse_id.in_(mine), Transfer.to_warehouse_id.in_(mine)),
    )
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = ctx.db.execute(stmt).scalar_one_or_none()
    if row is None:
        raise NotFound("Transfer not found", code="transfer_not_found")
    return row


def may(ctx: TenantContext, permission: str, warehouse_id: UUID) -> bool:
    """Whether the person holds the permission for this warehouse, visible or not."""
    branch_id = ctx.db.execute(
        select(Warehouse.branch_id).where(Warehouse.tenant_id == ctx.tenant_id, Warehouse.id == warehouse_id)
    ).scalar_one()
    return ctx.grants.has(permission, branch_id)


def _require(ctx: TenantContext, permission: str, warehouse_id: UUID) -> None:
    if not may(ctx, permission, warehouse_id):
        raise PermissionDenied(permission=permission)


def request_transfer(ctx: TenantContext, body: TransferIn) -> UUID:
    """Either side may ask. Both warehouses must exist; the other one may belong to a branch one cannot see."""
    known = {
        w.id: w
        for w in ctx.db.execute(
            select(Warehouse).where(
                Warehouse.tenant_id == ctx.tenant_id,
                Warehouse.id.in_((body.from_warehouse_id, body.to_warehouse_id)),
            )
        ).scalars()
    }
    if len(known) != 2:
        raise NotFound("Warehouse not found", code="warehouse_not_found")
    if not any(ctx.grants.has("stock:move", w.branch_id) for w in known.values()):
        raise PermissionDenied(permission="stock:move")
    if not all(w.is_active for w in known.values()):
        raise Conflict("One of the warehouses is closed", code="warehouse_closed")
    for i in body.lines:
        _known_variant(ctx, i.variant_id)
    row = Transfer(
        id=uuid4(), tenant_id=ctx.tenant_id, number=purchasing.next_number(ctx, "TRF"), status="requested",
        from_warehouse_id=body.from_warehouse_id, to_warehouse_id=body.to_warehouse_id, note=body.note,
        requested_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    ctx.db.add_all(
        TransferLine(tenant_id=ctx.tenant_id, transfer_id=row.id, **i.model_dump()) for i in body.lines
    )
    ctx.db.flush()
    _audit(ctx, "transfer.requested", "transfer", row.id, {"number": row.number})
    return row.id


def send_transfer(ctx: TenantContext, transfer_id: UUID) -> None:
    row = get_transfer(ctx, transfer_id, lock=True)
    _require(ctx, "stock:move", row.from_warehouse_id)
    if row.status != "requested":
        raise Conflict(f"This transfer is already {row.status}", code="invalid_transition")
    lines = list(
        ctx.db.execute(
            select(TransferLine)
            .where(TransferLine.tenant_id == ctx.tenant_id, TransferLine.transfer_id == row.id)
            .order_by(TransferLine.variant_id)
        ).scalars()
    )
    ledger = Ledger(
        ctx, [i.variant_id for i in lines], kind="transfer", reference=("transfer", row.id, row.number)
    )
    for line in lines:
        for _, batch, bin_, quantity in _pick(ctx, row.from_warehouse_id, line.variant_id, line.quantity):
            ledger.shift(batch, bin_, None, quantity)
            found = ctx.db.execute(
                select(TransferItem).where(
                    TransferItem.tenant_id == ctx.tenant_id, TransferItem.transfer_id == row.id,
                    TransferItem.batch_id == batch.id,
                )
            ).scalar_one_or_none()  # fmt: skip
            if found:  # The same batch from a second bin
                found.sent += quantity
            else:
                ctx.db.add(
                    TransferItem(
                        id=uuid4(), tenant_id=ctx.tenant_id, transfer_id=row.id, variant_id=line.variant_id,
                        batch_id=batch.id, sent=quantity,
                    )
                )  # fmt: skip
            ctx.db.flush()
    row.status, row.sent_by, row.sent_at = "in_transit", ctx.user_id, _now()
    ctx.db.flush()
    _audit(ctx, "transfer.sent", "transfer", row.id, {"number": row.number})


def _transfer_items(ctx: TenantContext, transfer_id: UUID) -> dict[UUID, TransferItem]:
    return {
        i.id: i
        for i in ctx.db.execute(
            select(TransferItem)
            .where(TransferItem.tenant_id == ctx.tenant_id, TransferItem.transfer_id == transfer_id)
            .order_by(TransferItem.id)
            .execution_options(populate_existing=True)
        ).scalars()
    }


def _close_if_done(row: Transfer, items: Iterable[TransferItem]) -> None:
    if all(i.received + i.lost == i.sent for i in items):
        row.status, row.closed_at = "received", _now()


def receive_transfer(ctx: TenantContext, transfer_id: UUID, body: TransferReceiveIn) -> None:
    """What arrived. The rest stays in transit until it arrives too or is written off."""
    row = get_transfer(ctx, transfer_id, lock=True)
    _require(ctx, "stock:move", row.to_warehouse_id)
    if row.status != "in_transit":
        raise Conflict(f"This transfer is {row.status.replace('_', ' ')}", code="invalid_transition")
    items = _transfer_items(ctx, row.id)
    if {i.item_id for i in body.items} - items.keys():
        raise NotFound("Line not found", code="transfer_line_not_found")
    ledger = Ledger(
        ctx,
        [i.variant_id for i in items.values()],
        kind="transfer",
        reference=("transfer", row.id, row.number),
    )
    for part in body.items:
        item = items[part.item_id]
        if item.received + item.lost + part.quantity > item.sent:
            raise Conflict("More arrived than was sent. Count again", code="more_than_sent")
        target = receiving.bin_of(ctx, row.to_warehouse_id, hold=part.hold)
        item.received += part.quantity
        ledger.shift(ledger.batch(item.batch_id), None, target, part.quantity)
    row.received_by = ctx.user_id
    _close_if_done(row, items.values())
    ctx.db.flush()
    _audit(
        ctx,
        "transfer.received",
        "transfer",
        row.id,
        {"number": row.number, "complete": row.status == "received"},
    )


def write_off_transfer(ctx: TenantContext, transfer_id: UUID, reason: str) -> None:
    """Goods that never arrived. Not for whoever sent or received them."""
    row = get_transfer(ctx, transfer_id, lock=True)
    if not (
        may(ctx, "stock:approve", row.from_warehouse_id) or may(ctx, "stock:approve", row.to_warehouse_id)
    ):
        raise PermissionDenied(permission="stock:approve")
    if row.status != "in_transit":
        raise Conflict(f"This transfer is {row.status.replace('_', ' ')}", code="invalid_transition")
    _not_own(ctx, [row.sent_by, row.received_by], "Whoever sent or received the goods cannot write them off")
    items = _transfer_items(ctx, row.id)
    ledger = Ledger(
        ctx, [i.variant_id for i in items.values()], kind="transfer_loss", reference=("transfer", row.id, row.number),
        note=reason,
    )  # fmt: skip
    for item in items.values():
        if missing := item.sent - item.received - item.lost:
            item.lost += missing
            ledger.issue(ledger.batch(item.batch_id), None, missing)
    row.loss_reason = reason
    _close_if_done(row, items.values())
    ctx.db.flush()
    _audit(ctx, "transfer.written_off", "transfer", row.id, {"number": row.number}, reason)


def cancel_transfer(ctx: TenantContext, transfer_id: UUID, reason: str) -> None:
    row = get_transfer(ctx, transfer_id, lock=True)
    if row.requested_by != ctx.user_id:
        _require(ctx, "stock:move", row.from_warehouse_id)
    if row.status != "requested":
        raise Conflict("Only a transfer that was not sent can be cancelled", code="invalid_transition")
    row.status, row.closed_at = "cancelled", _now()
    ctx.db.flush()
    _audit(ctx, "transfer.cancelled", "transfer", row.id, {"number": row.number}, reason)


# --- Counts ---------------------------------------------------------------------------------------------


def start_stocktake(ctx: TenantContext, body: StocktakeIn) -> UUID:
    warehouse = get_warehouse(ctx, body.warehouse_id, "stock:adjust")
    _lock_warehouse(ctx, warehouse.id)
    busy = select(Stocktake.id).where(
        Stocktake.tenant_id == ctx.tenant_id, Stocktake.warehouse_id == warehouse.id,
        Stocktake.status.in_(("counting", "submitted")),
    )  # fmt: skip
    if ctx.db.execute(busy).first():
        raise Conflict("This warehouse is being counted already", code="stocktake_open")
    stmt = select(StockBalance).where(
        StockBalance.tenant_id == ctx.tenant_id,
        StockBalance.warehouse_id == warehouse.id,
        StockBalance.on_hand > 0,
    )
    if body.category_id:
        stmt = stmt.join(
            Variant, (Variant.tenant_id == StockBalance.tenant_id) & (Variant.id == StockBalance.variant_id)
        ).join(
            Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id)
        ).where(Product.category_id == body.category_id)  # fmt: skip
    rows = list(ctx.db.execute(stmt.limit(MAX_COUNT_LINES + 1)).scalars())
    if not rows:
        raise Conflict("There is nothing to count", code="nothing_to_count")
    if len(rows) > MAX_COUNT_LINES:
        raise Conflict("Too much for one count. Choose a category", code="count_too_large")
    row = Stocktake(
        id=uuid4(), tenant_id=ctx.tenant_id, number=purchasing.next_number(ctx, "CNT"), warehouse_id=warehouse.id,
        status="counting", note=body.note, created_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    ctx.db.add_all(
        StocktakeLine(
            id=uuid4(), tenant_id=ctx.tenant_id, stocktake_id=row.id, variant_id=b.variant_id, batch_id=b.batch_id,
            warehouse_id=warehouse.id, bin_id=b.bin_id,
        )
        for b in rows
    )  # fmt: skip
    ctx.db.flush()
    _audit(ctx, "stocktake.started", "stocktake", row.id, {"number": row.number, "lines": len(rows)})
    return row.id


def get_stocktake(ctx: TenantContext, stocktake_id: UUID, *, lock: bool = False) -> Stocktake:
    stmt = select(Stocktake).where(
        Stocktake.tenant_id == ctx.tenant_id,
        Stocktake.id == stocktake_id,
        Stocktake.warehouse_id.in_(warehouse_ids(ctx)),
    )
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = ctx.db.execute(stmt).scalar_one_or_none()
    if row is None:
        raise NotFound("Count not found", code="stocktake_not_found")
    return row


def _counting(ctx: TenantContext, stocktake_id: UUID, status: str = "counting") -> Stocktake:
    row = get_stocktake(ctx, stocktake_id, lock=True)
    get_warehouse(ctx, row.warehouse_id, "stock:adjust" if status == "counting" else "stock:approve")
    if row.status != status:
        raise Conflict(f"This count is {row.status}", code="invalid_transition")
    return row


def _lines(ctx: TenantContext, stocktake_id: UUID) -> list[StocktakeLine]:
    return list(
        ctx.db.execute(
            select(StocktakeLine)
            .where(StocktakeLine.tenant_id == ctx.tenant_id, StocktakeLine.stocktake_id == stocktake_id)
            .order_by(StocktakeLine.id)
            .execution_options(populate_existing=True)
        ).scalars()
    )


def add_stocktake_line(ctx: TenantContext, stocktake_id: UUID, body: StocktakeLineIn) -> None:
    """A batch that lies where the books have none."""
    row = _counting(ctx, stocktake_id)
    bin_ = _open_bin(ctx, row.warehouse_id, body.bin_id)
    batch = _batch(ctx, body.batch_id)
    if any((i.batch_id, i.bin_id) == (batch.id, bin_.id) for i in _lines(ctx, row.id)):
        raise Conflict("This batch and bin are on the list already", code="duplicate_line")
    ctx.db.add(
        StocktakeLine(
            id=uuid4(), tenant_id=ctx.tenant_id, stocktake_id=row.id, variant_id=batch.variant_id, batch_id=batch.id,
            warehouse_id=row.warehouse_id, bin_id=bin_.id,
        )
    )  # fmt: skip
    ctx.db.flush()


def count(ctx: TenantContext, stocktake_id: UUID, body: CountsIn) -> None:
    row = _counting(ctx, stocktake_id)
    lines = {i.id: i for i in _lines(ctx, row.id)}
    if {c.line_id for c in body.counts} - lines.keys():
        raise NotFound("Line not found", code="stocktake_line_not_found")
    ledger = Ledger(
        ctx, [lines[c.line_id].variant_id for c in body.counts], kind="count",
        reference=("stocktake", row.id, row.number),
    )  # fmt: skip
    for c in body.counts:
        line = lines[c.line_id]
        bin_ = get_bin(ctx, row.warehouse_id, line.bin_id)
        line.expected = ledger.balance(ledger.batch(line.batch_id), bin_).on_hand
        line.counted, line.counted_by, line.counted_at = c.counted, ctx.user_id, _now()
    ctx.db.flush()


def submit_stocktake(ctx: TenantContext, stocktake_id: UUID) -> None:
    row = _counting(ctx, stocktake_id)
    missing = sum(i.counted is None for i in _lines(ctx, row.id))
    if missing:
        raise Conflict(
            f"{missing} lines are not counted yet. Enter zero where nothing was found",
            code="count_incomplete",
        )
    row.status, row.submitted_by = "submitted", ctx.user_id
    ctx.db.flush()
    _audit(ctx, "stocktake.submitted", "stocktake", row.id, {"number": row.number})


def counted_by(ctx: TenantContext, row: Stocktake) -> set[UUID | None]:
    return {row.submitted_by, *(i.counted_by for i in _lines(ctx, row.id))}


def decide_stocktake(ctx: TenantContext, stocktake_id: UUID, *, approve: bool, note: str) -> None:
    row = _counting(ctx, stocktake_id, "submitted")
    _not_own(ctx, counted_by(ctx, row), "Someone who did not count has to decide")
    if approve:
        lines = [i for i in _lines(ctx, row.id) if i.counted != i.expected]
        ledger = Ledger(
            ctx,
            [i.variant_id for i in lines],
            kind="count",
            reference=("stocktake", row.id, row.number),
            note=note,
        )
        for i in lines:
            batch, bin_ = ledger.batch(i.batch_id), get_bin(ctx, row.warehouse_id, i.bin_id)
            difference = (i.counted or ZERO) - (i.expected or ZERO)
            if difference > 0:
                ledger.found(batch, bin_, difference)
            else:
                ledger.issue(batch, bin_, -difference)
        row.status, row.decided_by, row.decided_at = "approved", ctx.user_id, _now()
    else:
        row.status, row.submitted_by = "counting", None
    row.decision_note = note or None
    ctx.db.flush()
    action = "stocktake.approved" if approve else "stocktake.returned"
    _audit(ctx, action, "stocktake", row.id, {"number": row.number}, note)


def cancel_stocktake(ctx: TenantContext, stocktake_id: UUID, reason: str) -> None:
    row = get_stocktake(ctx, stocktake_id, lock=True)
    get_warehouse(ctx, row.warehouse_id, "stock:approve")
    if row.status not in ("counting", "submitted"):
        raise Conflict(f"This count is {row.status}", code="invalid_transition")
    row.status, row.decided_by, row.decided_at, row.decision_note = "cancelled", ctx.user_id, _now(), reason
    ctx.db.flush()
    _audit(ctx, "stocktake.cancelled", "stocktake", row.id, {"number": row.number}, reason)


# --- Reorder levels -------------------------------------------------------------------------------------


def set_rule(ctx: TenantContext, body: RuleIn) -> None:
    warehouse = get_warehouse(ctx, body.warehouse_id)
    _known_variant(ctx, body.variant_id)
    levels = {"minimum": body.minimum, "target": body.target}
    ctx.db.execute(
        insert(ReorderRule)
        .values(tenant_id=ctx.tenant_id, **body.model_dump())
        .on_conflict_do_update(index_elements=["tenant_id", "warehouse_id", "variant_id"], set_=levels)
    )
    _audit(
        ctx, "reorder_rule.set", "variant", body.variant_id,
        {"warehouse": warehouse.code, **{k: str(v) for k, v in levels.items()}},
    )  # fmt: skip


def remove_rule(ctx: TenantContext, warehouse_id: UUID, variant_id: UUID) -> None:
    warehouse = get_warehouse(ctx, warehouse_id, active=False)
    gone = ctx.db.execute(
        delete(ReorderRule)
        .where(
            ReorderRule.tenant_id == ctx.tenant_id, ReorderRule.warehouse_id == warehouse.id,
            ReorderRule.variant_id == variant_id,
        )
        .returning(ReorderRule.variant_id)
    ).first()  # fmt: skip
    if gone is None:
        raise NotFound("Reorder level not found", code="rule_not_found")
    _audit(ctx, "reorder_rule.removed", "variant", variant_id, {"warehouse": warehouse.code})
