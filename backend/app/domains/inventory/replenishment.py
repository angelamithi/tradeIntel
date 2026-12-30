"""What to buy next, worked out from sales, stock and orders. A suggestion: a person asks for the goods.

Pure arithmetic on recorded figures, no forecast by AI. Explained in docs/replenishment.md.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from statistics import median
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import case, func, select

from app.domains.catalogue.models import Product, Variant
from app.domains.inventory import reports
from app.domains.inventory.models import StockItem, StockMovement
from app.domains.purchasing.models import PurchaseOrder, PurchaseOrderItem, Receipt, ReceiptItem
from app.domains.sales.models import Delivery, DeliveryItem, SalesOrder, SalesOrderItem
from app.domains.sourcing.schemas import QuoteOut
from app.domains.sourcing.service import open_quotes, today
from app.security.authz import TenantContext

ZERO = Decimal(0)
MIN_DAYS, GOOD_DAYS, GOOD_SALES = 14, 60, 5


class Suggestion(BaseModel):
    variant_id: UUID
    product: str
    sku: str
    base_unit_code: str
    sold: Decimal  # Units in the period, less returns
    sales: int  # Deliveries with this product
    history_days: int
    per_day: Decimal
    in_stock: Decimal  # Everywhere, also in transit and on hold
    promised: Decimal  # Ordered by customers, not sent
    on_order: Decimal  # From suppliers
    lasts_days: int | None  # With what is on order. Null without sales
    lead_days: int | None
    lead_source: Literal["orders", "offer"] | None
    order_by: date | None
    suggested: Decimal | None  # Null: not enough is known, see `reason`
    reason: Literal["buy", "enough", "no_sales", "short_history", "no_lead_time"]
    is_reliable: bool
    supplier_name: str | None  # Below: only for those who may see offers
    unit_cost: Decimal | None
    order_cost: Decimal | None


@dataclass(frozen=True)
class Plan:
    suggested: Decimal
    lasts_days: int
    order_by_in: int


def plan(
    per_day: Decimal, position: Decimal, lead: int, safety: int, cover: int, step: Decimal, minimum: Decimal
) -> Plan:
    """Buy when what is left would run out before a delivery ordered today arrives, with `safety` days to
    spare.
    Then buy enough for the time until it arrives, the safety and `cover` more days, in whole packs."""
    lasts = int(max(position, ZERO) / per_day)
    wait = lasts - lead - safety
    if wait > 0:
        return Plan(ZERO, lasts, wait)
    need = max(per_day * (lead + safety + cover) - position, minimum)
    return Plan((need / step).to_integral_value(ROUND_CEILING) * step, lasts, 0)


def _lead_times(ctx: TenantContext, ids: Sequence[UUID]) -> dict[UUID, int]:
    """Median days from approval to the first receipt, over all orders of the last two years."""
    first = func.min(Receipt.received_on)
    approved = func.date(func.timezone(ctx.tenant.timezone, PurchaseOrder.approved_at))
    rows = ctx.db.execute(
        select(PurchaseOrderItem.variant_id, first - approved)
        .join(
            PurchaseOrder,
            (PurchaseOrder.tenant_id == PurchaseOrderItem.tenant_id)
            & (PurchaseOrder.id == PurchaseOrderItem.order_id),
        )
        .join(
            ReceiptItem,
            (ReceiptItem.tenant_id == PurchaseOrderItem.tenant_id)
            & (ReceiptItem.order_item_id == PurchaseOrderItem.id),
        )
        .join(Receipt, (Receipt.tenant_id == ReceiptItem.tenant_id) & (Receipt.id == ReceiptItem.receipt_id))
        .where(
            PurchaseOrderItem.tenant_id == ctx.tenant_id,
            PurchaseOrderItem.variant_id.in_(ids),
            Receipt.voided_at.is_(None),
            PurchaseOrder.approved_at >= datetime.now(UTC) - timedelta(days=730),
        )
        .group_by(PurchaseOrderItem.id, PurchaseOrder.approved_at)
    )
    found: dict[UUID, list[int]] = {}
    for variant_id, days in rows:
        found.setdefault(variant_id, []).append(max(days, 0))
    return {v: round(median(d)) for v, d in found.items()}


def suggest(
    ctx: TenantContext, *, days: int = 90, safety: int = 14, cover: int = 30, limit: int = 300
) -> list[Suggestion]:
    """For the whole organisation. What runs out first comes first."""
    t, day = ctx.tenant_id, today(ctx)
    since = datetime.now(UTC) - timedelta(days=days)
    sale = StockMovement.kind == "sale"
    moved = (
        select(
            StockMovement.variant_id,
            (
                -func.coalesce(
                    func.sum(
                        case(
                            (StockMovement.kind.in_(("sale", "customer_return")), StockMovement.quantity),
                            else_=0,
                        )
                    ).filter(StockMovement.created_at >= since),
                    0,
                )
            ).label("sold"),
            func.count(StockMovement.reference_id.distinct())
            .filter(sale, StockMovement.created_at >= since)
            .label("sales"),
            func.min(StockMovement.created_at).label("first"),
        )
        .where(StockMovement.tenant_id == t)
        .group_by(StockMovement.variant_id)
        .subquery()
    )
    gone = (
        select(func.coalesce(func.sum(DeliveryItem.quantity), 0))
        .join(
            Delivery,
            (Delivery.tenant_id == DeliveryItem.tenant_id) & (Delivery.id == DeliveryItem.delivery_id),
        )
        .where(
            DeliveryItem.tenant_id == SalesOrderItem.tenant_id,
            DeliveryItem.order_item_id == SalesOrderItem.id,
            Delivery.status.in_(("dispatched", "delivered")),
        )
        .correlate(SalesOrderItem)
        .scalar_subquery()
    )
    promised: dict[UUID, Decimal] = {
        v: q
        for v, q in ctx.db.execute(
            select(
                SalesOrderItem.variant_id,
                func.sum(SalesOrderItem.quantity * SalesOrderItem.units_per_pack - gone),
            )
            .join(
                SalesOrder,
                (SalesOrder.tenant_id == SalesOrderItem.tenant_id)
                & (SalesOrder.id == SalesOrderItem.order_id),
            )
            .where(
                SalesOrderItem.tenant_id == t,
                SalesOrder.status == "confirmed",
                SalesOrder.closed_short.is_(False),
            )
            .group_by(SalesOrderItem.variant_id)
        )
    }
    rows = ctx.db.execute(
        select(Variant, Product.name, StockItem.quantity, moved.c.sold, moved.c.sales, moved.c.first)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .join(StockItem, (StockItem.tenant_id == Variant.tenant_id) & (StockItem.variant_id == Variant.id))
        .join(moved, moved.c.variant_id == Variant.id)
        .where(Variant.tenant_id == t, Variant.is_active)
        .order_by(moved.c.sold.desc(), Variant.sku)
        .limit(limit)
    ).all()
    ids = [r[0].id for r in rows]
    ordered, leads = reports.on_order(ctx, ids), _lead_times(ctx, ids)
    quotes: dict[UUID, QuoteOut] = {}
    for offer in open_quotes(ctx, ids):
        quotes.setdefault(offer.variant_id, offer)  # The cheapest comes first
    show = ctx.grants.has("supplier:read_cost")
    out = []
    for variant, product, quantity, sold, sales, first in rows:
        q = quotes.get(variant.id)
        history = min(days, max((datetime.now(UTC) - first).days, 1))
        per_day = max(sold, ZERO) / history
        lead = leads.get(variant.id, q.lead_time_days if q else None)
        waiting, coming = promised.get(variant.id, ZERO), ordered.get(variant.id, ZERO)
        position = quantity + coming - waiting
        p: Plan | None = None
        reason: Literal["buy", "enough", "no_sales", "short_history", "no_lead_time"]
        if per_day == 0:
            reason = "no_sales"
        elif history < MIN_DAYS:
            reason = "short_history"
        elif lead is None:
            reason = "no_lead_time"
        else:
            step = q.units_per_pack if q else Decimal(1)
            p = plan(per_day, position, lead, safety, cover, step, q.minimum_order_units if q else ZERO)
            reason = "buy" if p.suggested else "enough"
        cost = q.landed_cost_per_unit if q and show else None
        out.append(
            Suggestion(
                variant_id=variant.id,
                product=f"{product}, {variant.name}",
                sku=variant.sku,
                base_unit_code=variant.base_unit_code,
                sold=sold,
                sales=sales,
                history_days=history,
                per_day=round(per_day, 2),
                in_stock=quantity,
                promised=waiting,
                on_order=coming,
                lasts_days=int(max(position, ZERO) / per_day) if per_day and history >= MIN_DAYS else None,
                lead_days=lead,
                lead_source=None if lead is None else "orders" if variant.id in leads else "offer",
                order_by=day + timedelta(days=p.order_by_in) if p else None,
                suggested=p.suggested if p else None,
                reason=reason,
                is_reliable=history >= GOOD_DAYS and sales >= GOOD_SALES,
                supplier_name=q.supplier_name if q and show else None,
                unit_cost=cost,
                order_cost=round(cost * p.suggested, 2) if cost is not None and p and p.suggested else None,
            )
        )
    order = {"buy": 0, "no_lead_time": 1, "short_history": 1, "enough": 2, "no_sales": 3}
    return sorted(
        out, key=lambda s: (order[s.reason], s.lasts_days if s.lasts_days is not None else 10**6, s.sku)
    )
