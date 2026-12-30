from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import case, func, select

from app.domains.imports.models import LandedCost, Shipment
from app.domains.imports.routes import LATE as LATE_SHIPMENT
from app.domains.purchasing import service as purchasing
from app.domains.purchasing.models import PurchaseOrder, PurchaseOrderItem, Receipt, ReceiptItem
from app.security.authz import TenantContext

OPEN = ("approved", "confirmed", "partially_received")


class OrderTotal(BaseModel):
    currency: str
    open_value: Decimal  # Approved orders, goods not yet accepted, before a discount on the whole order
    to_pay: Decimal  # Of orders that are not closed


class SupplyPart(BaseModel):
    """Orders and shipments as recorded. Goods that are ordered are not yet stock."""

    orders_waiting: int | None  # For approval
    orders_open: int | None
    orders_late: int | None
    totals: list[OrderTotal]
    shipments_moving: int
    shipments_late: int
    costings_waiting: int | None


def supply(ctx: TenantContext) -> SupplyPart:
    db, t = ctx.db, ctx.tenant_id
    moving, late = db.execute(
        select(
            func.count(case((Shipment.status.in_(("in_transit", "arrived", "cleared")), 1))),
            func.count(case((LATE_SHIPMENT, 1))),
        ).where(Shipment.tenant_id == t)
    ).one()
    part = SupplyPart(
        orders_waiting=None, orders_open=None, orders_late=None, totals=[], shipments_moving=moving,
        shipments_late=late, costings_waiting=None,
    )  # fmt: skip
    if not ctx.grants.has("purchase:read_cost"):
        return part
    part.orders_waiting, part.orders_open, part.orders_late = db.execute(
        select(
            func.count(case((PurchaseOrder.status == "pending", 1))),
            func.count(case((PurchaseOrder.status.in_(OPEN), 1))),
            func.count(case((purchasing.LATE, 1))),
        ).where(PurchaseOrder.tenant_id == t)
    ).one()
    part.costings_waiting = db.execute(
        select(func.count()).where(LandedCost.tenant_id == t, LandedCost.status == "submitted")
    ).scalar_one()
    accepted = (
        select(func.coalesce(func.sum(ReceiptItem.received - ReceiptItem.rejected), 0))
        .join(Receipt, (Receipt.tenant_id == ReceiptItem.tenant_id) & (Receipt.id == ReceiptItem.receipt_id))
        .where(
            ReceiptItem.tenant_id == PurchaseOrderItem.tenant_id,
            ReceiptItem.order_item_id == PurchaseOrderItem.id,
            Receipt.voided_at.is_(None),
        )
        .correlate(PurchaseOrderItem)
        .scalar_subquery()
    )
    left = func.greatest(PurchaseOrderItem.quantity - accepted / PurchaseOrderItem.units_per_pack, 0)
    values = {
        c: v
        for c, v in db.execute(
            select(PurchaseOrder.currency, func.sum(left * PurchaseOrderItem.unit_price))
            .join(
                PurchaseOrderItem,
                (PurchaseOrderItem.tenant_id == PurchaseOrder.tenant_id)
                & (PurchaseOrderItem.order_id == PurchaseOrder.id),
            )
            .where(PurchaseOrder.tenant_id == t, PurchaseOrder.status.in_(OPEN))
            .group_by(PurchaseOrder.currency)
        )
    }
    each = (
        select(PurchaseOrder.currency, (purchasing.TOTAL - purchasing.PAID).label("due"))
        .where(PurchaseOrder.tenant_id == t, PurchaseOrder.status.in_(purchasing.RECEIVABLE))
        .subquery()
    )
    due = {
        c: v for c, v in db.execute(select(each.c.currency, func.sum(each.c.due)).group_by(each.c.currency))
    }
    part.totals = [
        OrderTotal(
            currency=c,
            open_value=round(values.get(c, Decimal(0)), 2),
            to_pay=round(due.get(c, Decimal(0)), 2),
        )
        for c in sorted(values.keys() | due.keys())
    ]
    return part
