"""Receipts become stock, and landed costs become its value. Called by purchasing and imports."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import cast
from uuid import UUID

from sqlalchemy import select

from app.core.errors import Conflict, NotFound, Unprocessable
from app.domains.catalogue import service as catalogue
from app.domains.imports.costing import allocate
from app.domains.imports.models import LandedCost, LandedCostLine, ShipmentItem
from app.domains.inventory.ledger import ZERO, Ledger, money
from app.domains.inventory.models import Bin, StockBatch, Warehouse
from app.domains.purchasing.models import PurchaseOrder, PurchaseOrderItem, Receipt, ReceiptItem
from app.security.authz import TenantContext


def warehouse_for(ctx: TenantContext, warehouse_id: UUID | None) -> Warehouse | None:
    """Where goods go. One warehouse needs no choice; before the first one exists, receipts wait to be
    booked."""
    rows = list(
        ctx.db.execute(
            select(Warehouse).where(Warehouse.tenant_id == ctx.tenant_id, Warehouse.is_active)
        ).scalars()
    )
    if warehouse_id:
        row = next((w for w in rows if w.id == warehouse_id), None)
        if row is None:
            raise NotFound("Warehouse not found", code="warehouse_not_found")
        return row
    if len(rows) > 1:
        raise Unprocessable("Say which warehouse the goods went to", code="warehouse_required")
    return rows[0] if rows else None


def bin_of(ctx: TenantContext, warehouse_id: UUID, *, hold: bool) -> Bin:
    """The first bin of that kind. Every warehouse is created with one of each, and keeps one."""
    return ctx.db.execute(
        select(Bin)
        .where(
            Bin.tenant_id == ctx.tenant_id,
            Bin.warehouse_id == warehouse_id,
            Bin.is_hold == hold,
            Bin.is_active,
        )
        .order_by(Bin.code != ("HOLD" if hold else "MAIN"), Bin.code)
        .limit(1)
    ).scalar_one()


def _values(ctx: TenantContext, receipt: Receipt) -> dict[UUID, tuple[Decimal, str]]:
    """What the accepted goods of each receipt line cost, and how sure that is.

    From the approved landed cost if there is one. Otherwise the price on the order at the rate of the
    day: final
    for goods without a shipment, provisional for the others.
    """
    db, t = ctx.db, ctx.tenant_id
    order = db.get_one(PurchaseOrder, receipt.order_id)
    lines = {
        i.id: i
        for i in db.execute(
            select(PurchaseOrderItem).where(
                PurchaseOrderItem.tenant_id == t, PurchaseOrderItem.order_id == order.id
            )
        ).scalars()
    }
    gross = sum((i.quantity * i.unit_price for i in lines.values()), ZERO)
    net = (gross - order.discount) / gross if gross else ZERO
    rate = catalogue.rate_on(db, t, order.currency, ctx.tenant.base_currency, receipt.received_on)
    items = db.execute(
        select(ReceiptItem).where(ReceiptItem.tenant_id == t, ReceiptItem.receipt_id == receipt.id)
    ).scalars()
    out: dict[UUID, tuple[Decimal, str]] = {}
    for i in items:
        accepted = i.received - i.rejected
        if accepted <= 0:
            continue
        landed = _landed(ctx, receipt.shipment_id, i) if receipt.shipment_id else None
        line = lines[i.order_item_id]
        if landed is not None:
            out[i.id] = landed, "final"
        elif rate is None:
            out[i.id] = ZERO, "missing"
        else:
            value = money(accepted / line.units_per_pack * line.unit_price * net * rate)
            out[i.id] = value, "provisional" if receipt.shipment_id else "final"
    return out


def _landed(ctx: TenantContext, shipment_id: UUID, item: ReceiptItem) -> Decimal | None:
    """The share of this receipt line in the approved landed cost, divided by accepted quantity."""
    db, t = ctx.db, ctx.tenant_id
    value = db.execute(
        select(LandedCostLine.inventory_value)
        .join(
            LandedCost,
            (LandedCost.tenant_id == LandedCostLine.tenant_id)
            & (LandedCost.id == LandedCostLine.landed_cost_id),
        )
        .join(
            ShipmentItem,
            (ShipmentItem.tenant_id == LandedCostLine.tenant_id)
            & (ShipmentItem.id == LandedCostLine.shipment_item_id),
        )
        .where(
            LandedCost.tenant_id == t,
            LandedCost.shipment_id == shipment_id,
            LandedCost.status == "approved",
            ShipmentItem.order_item_id == item.order_item_id,
        )
    ).scalar_one_or_none()
    if value is None:
        return None
    parts = db.execute(
        select(ReceiptItem.id, ReceiptItem.received - ReceiptItem.rejected)
        .join(Receipt, (Receipt.tenant_id == ReceiptItem.tenant_id) & (Receipt.id == ReceiptItem.receipt_id))
        .where(
            ReceiptItem.tenant_id == t,
            ReceiptItem.order_item_id == item.order_item_id,
            Receipt.shipment_id == shipment_id,
            Receipt.voided_at.is_(None),
            ReceiptItem.received > ReceiptItem.rejected,
        )
        .order_by(Receipt.created_at, ReceiptItem.id)
    ).all()
    shares = allocate(value, [q for _, q in parts])
    return next(share for (id_, _), share in zip(parts, shares, strict=True) if id_ == item.id)


class Labels:
    """What the receiver wrote about a line and wants to keep with the goods."""

    def __init__(self, hold: bool = False, lot: str | None = None, expires_on: date | None = None) -> None:
        self.hold, self.lot, self.expires_on = hold, lot, expires_on


def book(ctx: TenantContext, receipt: Receipt, warehouse: Warehouse, labels: dict[UUID, Labels]) -> None:
    """Put the accepted goods of a receipt into stock. `labels` is by order line."""
    receipt.warehouse_id = warehouse.id
    ctx.db.flush()
    values = _values(ctx, receipt)
    rows = ctx.db.execute(
        select(ReceiptItem, PurchaseOrderItem.variant_id)
        .join(
            PurchaseOrderItem,
            (PurchaseOrderItem.tenant_id == ReceiptItem.tenant_id)
            & (PurchaseOrderItem.id == ReceiptItem.order_item_id),
        )
        .where(ReceiptItem.tenant_id == ctx.tenant_id, ReceiptItem.receipt_id == receipt.id)
        .order_by(PurchaseOrderItem.position)
    ).all()
    ledger = Ledger(
        ctx, [v for _, v in rows], kind="receipt", reference=("goods_receipt", receipt.id, receipt.number)
    )
    bins = {hold: bin_of(ctx, warehouse.id, hold=hold) for hold in (False, True)}
    for position, (item, variant_id) in enumerate(rows, 1):
        if item.id not in values:
            continue
        value, status = values[item.id]
        label = labels.get(item.order_item_id, Labels())
        ledger.receive(
            variant_id=variant_id,
            number=f"{receipt.number}-{position}",
            bin_=bins[label.hold],
            quantity=item.received - item.rejected,
            value=value,
            cost_status=status,
            received_on=receipt.received_on,
            receipt_item_id=item.id,
            lot=label.lot,
            expires_on=label.expires_on,
        )


def batches_of(ctx: TenantContext, *conditions: object) -> list[tuple[StockBatch, Receipt]]:
    rows = ctx.db.execute(
        select(StockBatch, Receipt)
        .join(
            ReceiptItem,
            (ReceiptItem.tenant_id == StockBatch.tenant_id) & (ReceiptItem.id == StockBatch.receipt_item_id),
        )
        .join(Receipt, (Receipt.tenant_id == ReceiptItem.tenant_id) & (Receipt.id == ReceiptItem.receipt_id))
        .where(StockBatch.tenant_id == ctx.tenant_id, Receipt.voided_at.is_(None), *conditions)  # type: ignore[arg-type]
        .order_by(StockBatch.id)
    )
    return [(b, r) for b, r in rows]


def unbook(ctx: TenantContext, receipt: Receipt) -> None:
    """Before a receipt is voided. Does nothing for one that never reached the stock."""
    found = batches_of(ctx, Receipt.id == receipt.id)
    if not found:
        return
    ledger = Ledger(
        ctx, [b.variant_id for b, _ in found], kind="receipt_void",
        reference=("goods_receipt", receipt.id, receipt.number),
    )  # fmt: skip
    for b, _ in found:
        ledger.unreceive(ledger.batch(b.id))


def revalue(
    ctx: TenantContext, found: Sequence[tuple[StockBatch, Receipt]], reference: tuple[str, UUID, str]
) -> int:
    """Bring batches to what their goods cost by now. Returns how many changed."""
    ledger = Ledger(ctx, [b.variant_id for b, _ in found], kind="revaluation", reference=reference)
    values: dict[UUID, tuple[Decimal, str]] = {}
    for r in {r.id: r for _, r in found}.values():
        values |= _values(ctx, r)
    changed = 0
    for old, _ in found:
        batch = ledger.batch(old.id)
        value, status = values[cast(UUID, batch.receipt_item_id)]
        if (value, status) != (batch.value_in, batch.cost_status):
            ledger.revalue(batch, value, status)
            changed += 1
    return changed


def settle(ctx: TenantContext, shipment_id: UUID, number: str) -> None:
    """After a landed cost was approved, first or adjusted."""
    if found := batches_of(ctx, Receipt.shipment_id == shipment_id):
        revalue(ctx, found, ("shipment", shipment_id, number))


def recost(ctx: TenantContext, batch_id: UUID) -> None:
    """For goods that arrived before the exchange rate was entered."""
    found = batches_of(ctx, StockBatch.id == batch_id)
    if not found:
        raise NotFound("Batch not found", code="batch_not_found")
    batch, _ = found[0]
    if batch.cost_status != "missing":
        raise Conflict("This batch has a cost already", code="invalid_transition")
    if not revalue(ctx, found, ("stock_batch", batch.id, batch.number)):
        raise Conflict("There is still no exchange rate for that day", code="exchange_rate_missing")
