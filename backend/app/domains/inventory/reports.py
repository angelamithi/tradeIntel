"""Reading stock. Everything is limited to the warehouses the person may see."""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Select, and_, case, func, literal, or_, select, union_all

from app.core.errors import NotFound
from app.core.pagination import Page, PageParams, fetch_page
from app.domains.catalogue.models import Barcode, Product, Variant
from app.domains.identity.models import User
from app.domains.inventory import service
from app.domains.inventory.ledger import ZERO
from app.domains.inventory.models import (
    Bin,
    ReorderRule,
    Reservation,
    ReservationLine,
    StockBalance,
    StockBatch,
    StockItem,
    StockMovement,
    Transfer,
    TransferItem,
    Warehouse,
)
from app.domains.inventory.schemas import (
    AgeBucket,
    BatchOut,
    LevelOut,
    LookupOut,
    PlaceOut,
    ProblemOut,
    ReconciliationOut,
    ReorderOut,
    StockDetail,
)
from app.domains.purchasing.models import PurchaseOrder, PurchaseOrderItem, Receipt, ReceiptItem
from app.domains.sales.models import Allocation, Delivery, DeliveryItem
from app.domains.sourcing.service import today
from app.security.authz import TenantContext

MICRO = Decimal("0.000001")
OPEN = TransferItem.sent - TransferItem.received - TransferItem.lost


def sees_value(ctx: TenantContext) -> bool:
    """Value is kept per product for the whole organisation, so a branch cannot be shown a part of it."""
    return ctx.grants.has("purchase:read_cost") and service.sees_everything(ctx)


def _balances(ctx: TenantContext) -> Any:
    """Join of balance, batch, bin and warehouse the person may see."""
    return (
        select()
        .select_from(StockBalance)
        .join(
            StockBatch,
            (StockBatch.tenant_id == StockBalance.tenant_id) & (StockBatch.id == StockBalance.batch_id),
        )
        .join(Bin, (Bin.tenant_id == StockBalance.tenant_id) & (Bin.id == StockBalance.bin_id))
        .join(
            Warehouse,
            (Warehouse.tenant_id == StockBalance.tenant_id) & (Warehouse.id == StockBalance.warehouse_id),
        )
        .where(StockBalance.tenant_id == ctx.tenant_id, StockBalance.on_hand > 0, service.visible(ctx))
    )


def _blocked(ctx: TenantContext) -> Any:
    expired = func.coalesce(StockBatch.expires_on, today(ctx)) < today(ctx)
    return case((or_(Bin.is_hold, expired), StockBalance.on_hand - StockBalance.reserved), else_=0)


def _totals(ctx: TenantContext, warehouse_id: UUID | None = None, variant_id: UUID | None = None) -> Any:
    stmt = _balances(ctx).add_columns(
        StockBalance.variant_id.label("variant_id"),
        func.sum(StockBalance.on_hand).label("on_hand"),
        func.sum(StockBalance.reserved).label("reserved"),
        func.sum(_blocked(ctx)).label("blocked"),
    )
    if warehouse_id:
        stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
    if variant_id:
        stmt = stmt.where(StockBalance.variant_id == variant_id)
    return stmt.group_by(StockBalance.variant_id).subquery()


def _levels(ctx: TenantContext, totals: Any) -> Select[Any]:
    return (
        select(
            Variant,
            Product.name,
            totals.c.on_hand,
            totals.c.reserved,
            totals.c.blocked,
            StockItem.quantity,
            StockItem.value,
        )
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .outerjoin(totals, totals.c.variant_id == Variant.id)
        .outerjoin(
            StockItem, (StockItem.tenant_id == Variant.tenant_id) & (StockItem.variant_id == Variant.id)
        )
        .where(Variant.tenant_id == ctx.tenant_id)
    )


def _level(ctx: TenantContext, row: Any, transit: dict[UUID, Decimal] | None) -> dict[str, Any]:
    v, product, on_hand, reserved, blocked, quantity, value = row
    on_hand, reserved, blocked = on_hand or ZERO, reserved or ZERO, blocked or ZERO
    shown = sees_value(ctx) and quantity
    return {
        "variant_id": v.id, "product": f"{product}, {v.name}", "sku": v.sku, "base_unit_code":
        v.base_unit_code,
        "on_hand": on_hand, "reserved": reserved, "blocked": blocked, "available": on_hand - reserved -
        blocked,
        "in_transit": None if transit is None else transit.get(v.id, ZERO),
        "value": value if shown else (ZERO if sees_value(ctx) else None),
        "unit_cost": (value / quantity).quantize(MICRO, ROUND_HALF_UP) if shown else None,
    }  # fmt: skip


def _transit(ctx: TenantContext, variant_ids: list[UUID]) -> dict[UUID, Decimal] | None:
    if not service.sees_everything(ctx):
        return None
    return {
        v: q
        for v, q in ctx.db.execute(
            select(TransferItem.variant_id, func.sum(OPEN))
            .where(TransferItem.tenant_id == ctx.tenant_id, TransferItem.variant_id.in_(variant_ids))
            .group_by(TransferItem.variant_id)
        )
    }


def levels(
    ctx: TenantContext, page: PageParams, warehouse_id: UUID | None, text: str, everything: bool
) -> Page[LevelOut]:
    totals = _totals(ctx, warehouse_id)
    stmt = _levels(ctx, totals)
    if not everything:
        held = totals.c.on_hand > 0
        # Goods in transit are nowhere on hand, and would otherwise be missing from the list.
        stmt = stmt.where(
            held | (StockItem.quantity > 0) if service.sees_everything(ctx) and not warehouse_id else held
        )
    if text:
        stmt = stmt.where(
            or_(*(c.icontains(text, autoescape=True) for c in (Product.name, Variant.name, Variant.sku)))
        )
    rows, cursor = fetch_page(ctx.db, stmt, Variant, page)
    transit = _transit(ctx, [r[0].id for r in rows])
    return Page(items=[LevelOut(**_level(ctx, r, transit)) for r in rows], next_cursor=cursor)


def detail(ctx: TenantContext, variant_id: UUID) -> StockDetail:
    row = ctx.db.execute(
        _levels(ctx, _totals(ctx, variant_id=variant_id)).where(Variant.id == variant_id)
    ).one_or_none()
    if row is None:
        raise NotFound("Product not found", code="unknown_product")
    found = ctx.db.execute(
        _balances(ctx)
        .add_columns(StockBalance, StockBatch, Bin, Warehouse)
        .where(StockBalance.variant_id == variant_id)
        .order_by(StockBatch.received_on, StockBatch.created_at, StockBatch.id, Warehouse.name, Bin.code)
        .limit(500)
    ).all()
    day, value = today(ctx), sees_value(ctx)
    batches: dict[UUID, tuple[StockBatch, Decimal]] = {}
    places = []
    for balance, b, bin_, warehouse in found:
        batches[b.id] = b, batches.get(b.id, (b, ZERO))[1] + balance.on_hand
        places.append(
            PlaceOut(
                batch_id=b.id,
                batch_number=b.number,
                warehouse_id=warehouse.id,
                warehouse_name=warehouse.name,
                bin_id=bin_.id,
                bin_code=bin_.code,
                is_hold=bin_.is_hold,
                is_expired=b.expires_on is not None and b.expires_on < day,
                received_on=b.received_on,
                lot=b.lot,
                expires_on=b.expires_on,
                on_hand=balance.on_hand,
                reserved=balance.reserved,
            )
        )
    return StockDetail(
        **_level(ctx, row, _transit(ctx, [variant_id])),
        costing_method=ctx.tenant.stock_costing,
        places=places,
        batches=[
            BatchOut(
                id=b.id,
                number=b.number,
                source=b.source,
                received_on=b.received_on,
                lot=b.lot,
                expires_on=b.expires_on,
                quantity_in=b.quantity_in,
                on_hand=here,
                cost_status=b.cost_status,
                value_in=b.value_in if value else None,
            )
            for b, here in batches.values()
        ],
    )


def lookup(ctx: TenantContext, code: str) -> LookupOut:
    """What a scanner reads: a barcode, a SKU or a batch number."""
    t = ctx.tenant_id
    for matched, stmt in (
        ("barcode", select(Barcode.variant_id).where(Barcode.tenant_id == t, Barcode.code == code)),
        ("sku", select(Variant.id).where(Variant.tenant_id == t, func.upper(Variant.sku) == code.upper())),
        (
            "batch",
            select(StockBatch.variant_id).where(StockBatch.tenant_id == t, StockBatch.number == code.upper()),
        ),
    ):
        if found := ctx.db.execute(stmt.limit(1)).scalar_one_or_none():
            return LookupOut(code=code, matched=matched, variant_id=found)
    raise NotFound("Nothing in the catalogue has this code", code="unknown_code")


def movements(ctx: TenantContext, variant_id: UUID | None, warehouse_id: UUID | None) -> Select[Any]:
    stmt = (
        select(
            StockMovement,
            Product.name,
            Variant.name,
            Variant.base_unit_code,
            StockBatch.number,
            Warehouse.name,
            Bin.code,
            func.coalesce(User.full_name, "Not known").label("person"),
        )
        .join(
            Variant, (Variant.tenant_id == StockMovement.tenant_id) & (Variant.id == StockMovement.variant_id)
        )
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .join(
            StockBatch,
            (StockBatch.tenant_id == StockMovement.tenant_id) & (StockBatch.id == StockMovement.batch_id),
        )
        # A ledger never leaves a line out because a name cannot be shown.
        .outerjoin(User, User.id == StockMovement.created_by)
        .outerjoin(Bin, (Bin.tenant_id == StockMovement.tenant_id) & (Bin.id == StockMovement.bin_id))
        .outerjoin(
            Warehouse,
            (Warehouse.tenant_id == StockMovement.tenant_id) & (Warehouse.id == StockMovement.warehouse_id),
        )
        .where(StockMovement.tenant_id == ctx.tenant_id)
    )
    if not service.sees_everything(ctx):
        stmt = stmt.where(StockMovement.warehouse_id.in_(service.warehouse_ids(ctx)))
    if not sees_value(ctx):
        stmt = stmt.where(StockMovement.kind != "revaluation")
    if variant_id:
        stmt = stmt.where(StockMovement.variant_id == variant_id)
    if warehouse_id:
        stmt = stmt.where(StockMovement.warehouse_id == warehouse_id)
    return stmt


def reorder(
    ctx: TenantContext, *, low_only: bool, variant_id: UUID | None = None, limit: int = 500
) -> list[ReorderOut]:
    available = (
        _balances(ctx)
        .add_columns(
            StockBalance.warehouse_id.label("warehouse_id"),
            StockBalance.variant_id.label("variant_id"),
            func.sum(StockBalance.on_hand - StockBalance.reserved - _blocked(ctx)).label("free"),
        )
        .group_by(StockBalance.warehouse_id, StockBalance.variant_id)
        .subquery()
    )
    coming = (
        select(Transfer.to_warehouse_id, TransferItem.variant_id, func.sum(OPEN).label("coming"))
        .join(
            Transfer,
            (Transfer.tenant_id == TransferItem.tenant_id) & (Transfer.id == TransferItem.transfer_id),
        )
        .where(TransferItem.tenant_id == ctx.tenant_id, Transfer.status == "in_transit")
        .group_by(Transfer.to_warehouse_id, TransferItem.variant_id)
        .subquery()
    )
    free = func.coalesce(available.c.free, 0)
    stmt = (
        select(
            ReorderRule,
            Warehouse.name,
            Product.name,
            Variant.name,
            Variant.base_unit_code,
            free,
            func.coalesce(coming.c.coming, 0),
        )
        .join(
            Warehouse,
            (Warehouse.tenant_id == ReorderRule.tenant_id) & (Warehouse.id == ReorderRule.warehouse_id),
        )
        .join(Variant, (Variant.tenant_id == ReorderRule.tenant_id) & (Variant.id == ReorderRule.variant_id))
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .outerjoin(
            available,
            and_(
                available.c.warehouse_id == ReorderRule.warehouse_id,
                available.c.variant_id == ReorderRule.variant_id,
            ),
        )
        .outerjoin(
            coming,
            and_(
                coming.c.to_warehouse_id == ReorderRule.warehouse_id,
                coming.c.variant_id == ReorderRule.variant_id,
            ),
        )
        .where(ReorderRule.tenant_id == ctx.tenant_id, Warehouse.is_active, service.visible(ctx))
        .order_by((free / ReorderRule.minimum), Product.name, Variant.name, Warehouse.name)
        .limit(limit)
    )
    if low_only:
        stmt = stmt.where(free < ReorderRule.minimum)
    if variant_id:
        stmt = stmt.where(ReorderRule.variant_id == variant_id)
    rows = ctx.db.execute(stmt).all()
    ordered = on_order(ctx, [r[0].variant_id for r in rows]) if ctx.grants.has("purchase:read_cost") else None
    return [
        ReorderOut(
            warehouse_id=r.warehouse_id,
            warehouse_name=warehouse,
            variant_id=r.variant_id,
            product=f"{product}, {variant}",
            base_unit_code=unit,
            minimum=r.minimum,
            target=r.target,
            available=here,
            is_low=here < r.minimum,
            shortfall=max(r.target - here, ZERO),
            on_order=None if ordered is None else ordered.get(r.variant_id, ZERO),
            in_transit=moving,
        )
        for r, warehouse, product, variant, unit, here, moving in rows
    ]


def on_order(ctx: TenantContext, variant_ids: list[UUID]) -> dict[UUID, Decimal]:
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
    left = func.greatest(PurchaseOrderItem.quantity * PurchaseOrderItem.units_per_pack - accepted, 0)
    rows = ctx.db.execute(
        select(PurchaseOrderItem.variant_id, func.sum(left))
        .join(
            PurchaseOrder,
            (PurchaseOrder.tenant_id == PurchaseOrderItem.tenant_id)
            & (PurchaseOrder.id == PurchaseOrderItem.order_id),
        )
        .where(
            PurchaseOrderItem.tenant_id == ctx.tenant_id,
            PurchaseOrderItem.variant_id.in_(variant_ids),
            PurchaseOrder.status.in_(("approved", "confirmed", "partially_received")),
        )
        .group_by(PurchaseOrderItem.variant_id)
    )
    return {v: q for v, q in rows}


def ageing(ctx: TenantContext, warehouse_id: UUID | None, limit: int = 500) -> list[AgeBucket]:
    """How long the goods on hand have been here, since the day they were received. Oldest first."""
    age = literal(today(ctx)) - StockBatch.received_on

    def between(low: int, high: int | None) -> Any:
        inside = age >= low if high is None else and_(age >= low, age <= high)
        return func.coalesce(func.sum(case((inside, StockBalance.on_hand))), 0)

    oldest = func.min(StockBatch.received_on)
    stmt = (
        _balances(ctx)
        .join(
            Variant, (Variant.tenant_id == StockBalance.tenant_id) & (Variant.id == StockBalance.variant_id)
        )
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .add_columns(
            Variant.id,
            Product.name,
            Variant.name,
            Variant.base_unit_code,
            between(-10_000, 30),
            between(31, 90),
            between(91, 180),
            between(181, None),
            oldest,
        )
        .group_by(Variant.id, Product.name, Variant.name, Variant.base_unit_code)
        .order_by(oldest, Product.name, Variant.name)
        .limit(limit)
    )
    if warehouse_id:
        stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
    return [
        AgeBucket(
            variant_id=i,
            product=f"{product}, {name}",
            base_unit_code=unit,
            days_0_30=a,
            days_31_90=b,
            days_91_180=c,
            days_over_180=d,
            oldest=day,
        )
        for i, product, name, unit, a, b, c, d, day in ctx.db.execute(stmt)
    ]


def zero(column: Any) -> Any:
    return func.coalesce(column, 0)


def reconcile(ctx: TenantContext) -> ReconciliationOut:
    """Adds up the ledger and compares it with the running totals. Anything listed here is a defect."""
    db, t = ctx.db, ctx.tenant_id
    found: list[tuple[str, UUID, str]] = []

    moved = (
        select(
            StockMovement.variant_id, func.sum(StockMovement.quantity).label("q"),
            func.sum(StockMovement.value).label("v"),
        )
        .where(StockMovement.tenant_id == t)
        .group_by(StockMovement.variant_id)
        .subquery()
    )  # fmt: skip
    here = (
        select(StockBalance.variant_id, func.sum(StockBalance.on_hand).label("q"))
        .where(StockBalance.tenant_id == t)
        .group_by(StockBalance.variant_id)
        .subquery()
    )
    away = (
        select(TransferItem.variant_id, func.sum(OPEN).label("q"))
        .where(TransferItem.tenant_id == t)
        .group_by(TransferItem.variant_id)
        .subquery()
    )
    layers = (
        select(
            StockBatch.variant_id, func.sum(StockBatch.layer_quantity).label("q"),
            func.sum(StockBatch.layer_value).label("v"),
        )
        .where(StockBatch.tenant_id == t)
        .group_by(StockBatch.variant_id)
        .subquery()
    )  # fmt: skip
    items = db.execute(
        select(
            StockItem.variant_id, StockItem.quantity, StockItem.value, zero(moved.c.q), zero(moved.c.v),
            zero(here.c.q) + zero(away.c.q), zero(layers.c.q), zero(layers.c.v),
        )
        .outerjoin(moved, moved.c.variant_id == StockItem.variant_id)
        .outerjoin(here, here.c.variant_id == StockItem.variant_id)
        .outerjoin(away, away.c.variant_id == StockItem.variant_id)
        .outerjoin(layers, layers.c.variant_id == StockItem.variant_id)
        .where(StockItem.tenant_id == t)
    ).all()  # fmt: skip
    for variant_id, q, v, mq, mv, places, lq, lv in items:
        for kind, books, other in (
            ("ledger_quantity", q, mq),
            ("ledger_value", v, mv),
            ("places", q, places),
            *(
                (("fifo_quantity", q, lq), ("fifo_value", v, lv))
                if ctx.tenant.stock_costing == "fifo"
                else ()
            ),
        ):
            if books != other:
                shown = f"{books.normalize():f} against {other.normalize():f}"
                found.append(
                    (kind, variant_id, shown if sees_value(ctx) or "value" not in kind else "Differs")
                )

    ledger = (
        select(StockMovement.batch_id, StockMovement.bin_id, func.sum(StockMovement.quantity).label("q"))
        .where(StockMovement.tenant_id == t, StockMovement.bin_id.is_not(None))
        .group_by(StockMovement.batch_id, StockMovement.bin_id)
        .subquery()
    )
    for variant_id, on_hand, q in db.execute(
        select(StockBalance.variant_id, StockBalance.on_hand, zero(ledger.c.q))
        .outerjoin(
            ledger, and_(ledger.c.batch_id == StockBalance.batch_id, ledger.c.bin_id == StockBalance.bin_id)
        )
        .where(StockBalance.tenant_id == t, StockBalance.on_hand != zero(ledger.c.q))
        .limit(200)
    ):
        found.append(("bin", variant_id, f"{on_hand.normalize():f} against {q.normalize():f}"))

    lines = union_all(
        select(ReservationLine.batch_id, ReservationLine.bin_id, ReservationLine.quantity.label("quantity"))
        .join(
            Reservation,
            (Reservation.tenant_id == ReservationLine.tenant_id)
            & (Reservation.id == ReservationLine.reservation_id),
        )
        .where(ReservationLine.tenant_id == t, Reservation.status == "active"),
        select(Allocation.batch_id, Allocation.bin_id, Allocation.quantity).where(Allocation.tenant_id == t),
        select(DeliveryItem.batch_id, DeliveryItem.bin_id, DeliveryItem.quantity)
        .join(
            Delivery,
            (Delivery.tenant_id == DeliveryItem.tenant_id) & (Delivery.id == DeliveryItem.delivery_id),
        )
        .where(DeliveryItem.tenant_id == t, Delivery.status.in_(("picking", "packed"))),
    ).subquery()
    promised = (
        select(lines.c.batch_id, lines.c.bin_id, func.sum(lines.c.quantity).label("q"))
        .group_by(lines.c.batch_id, lines.c.bin_id)
        .subquery()
    )
    for variant_id, reserved, q in db.execute(
        select(StockBalance.variant_id, StockBalance.reserved, zero(promised.c.q))
        .outerjoin(
            promised,
            and_(promised.c.batch_id == StockBalance.batch_id, promised.c.bin_id == StockBalance.bin_id),
        )
        .where(StockBalance.tenant_id == t, StockBalance.reserved != zero(promised.c.q))
        .limit(200)
    ):
        found.append(("reserved", variant_id, f"{reserved.normalize():f} against {q.normalize():f}"))
    places = db.execute(
        select(func.count()).select_from(StockBalance).where(StockBalance.tenant_id == t)
    ).scalar_one()
    names = {
        i: f"{product}, {name}"
        for i, product, name in db.execute(
            select(Variant.id, Product.name, Variant.name)
            .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
            .where(Variant.tenant_id == t, Variant.id.in_({v for _, v, _ in found}))
        )
    }
    return ReconciliationOut(
        checked_products=len(items),
        checked_places=places,
        problems=[ProblemOut(kind=k, variant_id=v, product=names[v], detail=d) for k, v, d in found],
    )
