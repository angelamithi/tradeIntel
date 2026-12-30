from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import func, select

from app.domains.inventory import reports, service
from app.domains.inventory.models import (
    Adjustment,
    Reservation,
    StockBatch,
    StockItem,
    Stocktake,
    Transfer,
    Warehouse,
)
from app.security.authz import TenantContext


class StockPart(BaseModel):
    """As of now, for the warehouses the person may see. Not touched by the filters."""

    value: Decimal | None  # At cost, whole organisation, also goods in transit
    batches_without_cost: int | None  # Counted at zero until their exchange rate is entered
    batches_provisional: int | None  # At the price on the order until the landed cost is approved
    products_low: int
    adjustments_waiting: int
    counts_open: int
    transfers_open: int
    reservations_active: int


def stock(ctx: TenantContext) -> StockPart | None:
    """None before the first warehouse."""
    db, t = ctx.db, ctx.tenant_id
    if not db.execute(select(Warehouse.id).where(service.visible(ctx)).limit(1)).first():
        return None
    mine = service.warehouse_ids(ctx)

    def number(table: type[Adjustment | Stocktake | Reservation], *status: str) -> int:
        return db.execute(
            select(func.count())
            .select_from(table)
            .where(table.tenant_id == t, table.status.in_(status), table.warehouse_id.in_(mine))
        ).scalar_one()

    value = missing = provisional = None
    if reports.sees_value(ctx):
        value = db.execute(
            select(func.coalesce(func.sum(StockItem.value), 0)).where(StockItem.tenant_id == t)
        ).scalar_one()
        status = {
            s: n
            for s, n in db.execute(
                select(StockBatch.cost_status, func.count())
                .where(StockBatch.tenant_id == t, StockBatch.cost_status != "final")
                .group_by(StockBatch.cost_status)
            )
        }
        missing, provisional = status.get("missing", 0), status.get("provisional", 0)
    return StockPart(
        value=value,
        batches_without_cost=missing,
        batches_provisional=provisional,
        products_low=len(reports.reorder(ctx, low_only=True)),
        adjustments_waiting=number(Adjustment, "submitted"),
        counts_open=number(Stocktake, "counting", "submitted"),
        transfers_open=db.execute(
            select(func.count())
            .select_from(Transfer)
            .where(
                Transfer.tenant_id == t,
                Transfer.status.in_(("requested", "in_transit")),
                Transfer.from_warehouse_id.in_(mine) | Transfer.to_warehouse_id.in_(mine),
            )
        ).scalar_one(),
        reservations_active=number(Reservation, "active"),
    )
