from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import case, func, select
from sqlalchemy.orm import aliased

from app.api.deps import require
from app.core import idempotency
from app.core.errors import NotFound
from app.core.idempotency import IdempotencyKey, RequiredIdempotencyKey
from app.core.pagination import Page, PageParams, fetch_page, page_params, paginate
from app.domains.access.schemas import ReasonIn
from app.domains.identity.models import User
from app.domains.imports import service
from app.domains.imports.models import ChargeRate, LandedCost, Shipment, ShipmentEvent
from app.domains.imports.schemas import (
    ChargeEstimate,
    ChargeRateOut,
    CostIn,
    Costing,
    CostOut,
    EventIn,
    EventOut,
    GoodsRatesIn,
    LandedCostOut,
    LandedCostRow,
    RateIn,
    ShipmentIn,
    ShipmentItemOut,
    ShipmentItemsPut,
    ShipmentOut,
    ShipmentPatch,
    ShipmentRow,
    Status,
    SubmitCostingIn,
    Treatment,
)
from app.domains.purchasing.routes import names
from app.domains.purchasing.schemas import DecisionIn
from app.domains.sourcing.models import Supplier
from app.security.authz import TenantContext

router = APIRouter(tags=["imports"])
Paging = Annotated[PageParams, Depends(page_params)]
Read = Annotated[TenantContext, require("shipment:read_all")]
Manage = Annotated[TenantContext, require("shipment:manage")]
ReadCost = Annotated[TenantContext, require("purchase:read_cost")]
Approve = Annotated[TenantContext, require("landed_cost:approve")]
Customs = Annotated[TenantContext, require("customs:manage")]


def manage_costs(ctx: Manage) -> TenantContext:
    """Entering costs shows costs, so both permissions are needed."""
    ctx.check("purchase:read_cost")
    return ctx


ManageCost = Annotated[TenantContext, Depends(manage_costs)]

LATE = case(
    (
        Shipment.status.in_(("planned", "in_transit")) & (Shipment.expected_arrival < func.current_date()),
        True,
    ),
    else_=False,
)


def _rows(ctx: TenantContext, rows: Any) -> list[dict[str, Any]]:
    orders: dict[UUID, set[str]] = {}
    for s, _, o in service.shipment_items(ctx, [r[0].id for r in rows]):
        orders.setdefault(s.shipment_id, set()).add(o.number)
    return [
        {
            **{f: getattr(s, f) for f in ShipmentRow.model_fields if f not in ("is_late", "orders")},
            "is_late": late,
            "orders": sorted(orders.get(s.id, ())),
        }
        for s, late in rows
    ]


@router.get("/shipments")
def list_shipments(
    ctx: Read, page: Paging, status: Annotated[list[Status] | None, Query(max_length=7)] = None
) -> Page[ShipmentRow]:
    stmt: Any = select(Shipment, LATE).where(Shipment.tenant_id == ctx.tenant_id)
    if status:
        stmt = stmt.where(Shipment.status.in_(status))
    rows, cursor = fetch_page(ctx.db, stmt, Shipment, page)
    return Page(items=[ShipmentRow(**r) for r in _rows(ctx, rows)], next_cursor=cursor)


def _out(ctx: TenantContext, shipment_id: UUID) -> ShipmentOut:
    row = ctx.db.execute(
        select(Shipment, LATE)
        .where(Shipment.tenant_id == ctx.tenant_id, Shipment.id == shipment_id)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise NotFound("Shipment not found", code="shipment_not_found")
    s: Shipment = row[0]
    items = service.shipment_items(ctx, [s.id])
    arrived = service.received(ctx, [s.id])
    label = names(ctx, {i.variant_id for _, i, _ in items})
    suppliers = {
        i: n
        for i, n in ctx.db.execute(
            select(Supplier.id, Supplier.name).where(
                Supplier.tenant_id == ctx.tenant_id, Supplier.id.in_({o.supplier_id for _, _, o in items})
            )
        )
    }
    events = ctx.db.execute(
        select(ShipmentEvent, User.full_name)
        .join(User, User.id == ShipmentEvent.recorded_by)
        .where(ShipmentEvent.tenant_id == ctx.tenant_id, ShipmentEvent.shipment_id == s.id)
        .order_by(ShipmentEvent.occurred_on, ShipmentEvent.created_at)
    )
    lines = []
    for si, i, o in items:
        got, refused = arrived.get((s.id, i.id), (service.ZERO, service.ZERO))
        done = s.status in ("delivered", "closed")
        lines.append(
            ShipmentItemOut(
                id=si.id, order_id=o.id, order_number=o.number, supplier_name=suppliers[o.supplier_id],
                order_item_id=i.id, variant_id=i.variant_id, product=label[i.variant_id][0],
                base_unit_code=label[i.variant_id][1], quantity=si.quantity, weight_kg=si.weight_kg,
                volume_m3=si.volume_m3, received=got, rejected=refused,
                short=max(si.quantity - got + refused, service.ZERO) if done else None,
            )
        )  # fmt: skip
    return ShipmentOut(
        **_rows(ctx, [row])[0], version=s.version, containers=s.containers, customs_reference=s.customs_reference,
        expected_departure=s.expected_departure, departed_on=s.departed_on, delivered_on=s.delivered_on,
        costing_open=s.costing_open, items=lines,
        events=[
            EventOut(
                id=e.id, kind=e.kind, occurred_on=e.occurred_on, place=e.place, note=e.note, recorded_by_name=name,
                created_at=e.created_at, voided_at=e.voided_at, void_reason=e.void_reason,
            )
            for e, name in events
        ],
    )  # fmt: skip


@router.post("/shipments", status_code=201)
def create_shipment(
    body: ShipmentIn, response: Response, ctx: Manage, key: IdempotencyKey = None
) -> ShipmentOut:
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation="POST /shipments",
        body=body, model=ShipmentOut, action=lambda: _out(ctx, service.create_shipment(ctx, body)),
    )  # fmt: skip


@router.get("/shipments/{shipment_id}")
def get_shipment(shipment_id: UUID, ctx: Read) -> ShipmentOut:
    return _out(ctx, shipment_id)


@router.patch("/shipments/{shipment_id}")
def update_shipment(shipment_id: UUID, body: ShipmentPatch, ctx: Manage) -> ShipmentOut:
    service.update_shipment(ctx, shipment_id, body)
    return _out(ctx, shipment_id)


@router.put("/shipments/{shipment_id}/items")
def set_items(shipment_id: UUID, body: ShipmentItemsPut, ctx: Manage) -> ShipmentOut:
    """The whole list of goods. Goods of several orders can travel together, and an order in several shipments."""
    service.set_items(ctx, shipment_id, body)
    return _out(ctx, shipment_id)


@router.post("/shipments/{shipment_id}/events")
def add_event(shipment_id: UUID, body: EventIn, ctx: Manage) -> ShipmentOut:
    service.add_event(ctx, shipment_id, body)
    return _out(ctx, shipment_id)


@router.post("/shipments/{shipment_id}/events/{event_id}/void")
def void_event(shipment_id: UUID, event_id: UUID, body: ReasonIn, ctx: Manage) -> ShipmentOut:
    service.void_event(ctx, shipment_id, event_id, body.reason)
    return _out(ctx, shipment_id)


@router.post("/shipments/{shipment_id}/cancel")
def cancel_shipment(shipment_id: UUID, body: ReasonIn, ctx: Manage) -> ShipmentOut:
    service.cancel_shipment(ctx, shipment_id, body.reason)
    return _out(ctx, shipment_id)


# --- Costs ---


def _costs(ctx: TenantContext, shipment_id: UUID) -> list[CostOut]:
    service.get_shipment(ctx, shipment_id)
    costs = service.costs_of(ctx, shipment_id)
    done = service.settled(costs)
    numbers = {o.id: o.number for _, _, o in service.shipment_items(ctx, [shipment_id])}
    skip = ("is_settled", "order_number")
    return [
        CostOut(
            **{f: getattr(c, f) for f in CostOut.model_fields if f not in skip},
            is_settled=c.id in done,
            order_number=numbers.get(c.order_id) if c.order_id else None,
        )
        for c in costs
    ]


@router.get("/shipments/{shipment_id}/costs")
def list_costs(shipment_id: UUID, ctx: ReadCost) -> list[CostOut]:
    return _costs(ctx, shipment_id)


@router.post("/shipments/{shipment_id}/costs", status_code=201)
def add_cost(
    shipment_id: UUID, body: CostIn, response: Response, ctx: ManageCost, key: RequiredIdempotencyKey
) -> CostOut:
    def action() -> CostOut:
        cost_id = service.add_cost(ctx, shipment_id, body)
        return next(c for c in _costs(ctx, shipment_id) if c.id == cost_id)

    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        operation=f"POST /shipments/{shipment_id}/costs", body=body, model=CostOut, action=action,
    )  # fmt: skip


@router.post("/shipments/{shipment_id}/costs/{cost_id}/void", status_code=204)
def void_cost(shipment_id: UUID, cost_id: UUID, body: ReasonIn, ctx: ManageCost) -> None:
    service.void_cost(ctx, shipment_id, cost_id, body.reason)


@router.put("/shipments/{shipment_id}/goods-rates")
def set_goods_rates(shipment_id: UUID, body: GoodsRatesIn, ctx: ManageCost) -> Costing:
    service.set_goods_rates(ctx, shipment_id, body)
    return service.work_out(ctx, service.get_shipment(ctx, shipment_id), "absorb")


@router.get("/shipments/{shipment_id}/charge-estimate")
def estimate_charges(shipment_id: UUID, ctx: ReadCost) -> ChargeEstimate:
    return service.estimate_charges(ctx, shipment_id)


@router.get("/shipments/{shipment_id}/costing")
def get_costing(shipment_id: UUID, ctx: ReadCost, loss_treatment: Treatment = "absorb") -> Costing:
    """Landed cost from what is recorded now. An estimate until it was approved."""
    return service.work_out(ctx, service.get_shipment(ctx, shipment_id), loss_treatment)


@router.post("/shipments/{shipment_id}/costing/submit", status_code=201)
def submit_costing(shipment_id: UUID, body: SubmitCostingIn, ctx: ManageCost) -> LandedCostOut:
    return _landed(ctx, service.submit_costing(ctx, shipment_id, body))


@router.post("/shipments/{shipment_id}/costing/reopen")
def reopen_costing(shipment_id: UUID, body: ReasonIn, ctx: Approve) -> ShipmentOut:
    service.reopen_costing(ctx, shipment_id, body.reason)
    return _out(ctx, shipment_id)


# --- Landed costs ---


def _landed_rows(ctx: TenantContext) -> Any:
    by, decided = aliased(User), aliased(User)
    return (
        select(LandedCost, Shipment.number, by.full_name, decided.full_name)
        .join(
            Shipment, (Shipment.tenant_id == LandedCost.tenant_id) & (Shipment.id == LandedCost.shipment_id)
        )
        .join(by, by.id == LandedCost.submitted_by)
        .outerjoin(decided, decided.id == LandedCost.decided_by)
        .where(LandedCost.tenant_id == ctx.tenant_id)
    )


def _landed_row(ctx: TenantContext, row: Any) -> dict[str, Any]:
    c, number, by, decided = row
    return {
        "id": c.id, "shipment_id": c.shipment_id, "shipment_number": number, "version": c.version, "status": c.status,
        "total": c.total, "base_currency": c.base_currency, "submitted_by_name": by, "decided_by_name": decided,
        "can_decide": c.status == "submitted"
        and c.submitted_by != ctx.user_id
        and ctx.grants.has("landed_cost:approve"),
        "created_at": c.created_at, "decided_at": c.decided_at, "decision_note": c.decision_note, "note": c.note,
    }  # fmt: skip


def _landed(ctx: TenantContext, landed_cost_id: UUID) -> LandedCostOut:
    row = ctx.db.execute(_landed_rows(ctx).where(LandedCost.id == landed_cost_id)).one_or_none()
    if row is None:
        raise NotFound("Landed cost not found", code="landed_cost_not_found")
    return LandedCostOut(**_landed_row(ctx, row), costing=Costing.model_validate(row[0].payload))


@router.get("/landed-costs")
def list_landed_costs(
    ctx: ReadCost, page: Paging, shipment_id: UUID | None = None, waiting_only: bool = False
) -> Page[LandedCostRow]:
    stmt = _landed_rows(ctx)
    if shipment_id:
        stmt = stmt.where(LandedCost.shipment_id == shipment_id)
    if waiting_only:
        stmt = stmt.where(LandedCost.status == "submitted")
    return paginate(ctx.db, stmt, LandedCost, page, lambda r: LandedCostRow(**_landed_row(ctx, r)))


@router.get("/landed-costs/{landed_cost_id}")
def get_landed_cost(landed_cost_id: UUID, ctx: ReadCost) -> LandedCostOut:
    return _landed(ctx, landed_cost_id)


@router.post("/landed-costs/{landed_cost_id}/approve")
def approve_landed_cost(landed_cost_id: UUID, body: DecisionIn, ctx: Approve) -> LandedCostOut:
    service.decide_costing(ctx, landed_cost_id, approve=True, note=body.note)
    return _landed(ctx, landed_cost_id)


@router.post("/landed-costs/{landed_cost_id}/reject")
def reject_landed_cost(landed_cost_id: UUID, body: ReasonIn, ctx: Approve) -> LandedCostOut:
    service.decide_costing(ctx, landed_cost_id, approve=False, note=body.reason)
    return _landed(ctx, landed_cost_id)


# --- Duty and tax rates ---


@router.get("/charge-rates")
def list_charge_rates(
    ctx: Annotated[TenantContext, require("purchase:read_cost", "customs:manage")], page: Paging
) -> Page[ChargeRateOut]:
    """Entered by the organisation. The software contains no statutory rates."""
    stmt = select(ChargeRate).where(ChargeRate.tenant_id == ctx.tenant_id)
    return paginate(ctx.db, stmt, ChargeRate, page, lambda r: ChargeRateOut.model_validate(r[0]))


@router.post("/charge-rates", status_code=201)
def add_charge_rate(body: RateIn, ctx: Customs) -> ChargeRateOut:
    return ChargeRateOut.model_validate(service.add_charge_rate(ctx, body))


@router.post("/charge-rates/{rate_id}/withdraw")
def withdraw_charge_rate(rate_id: UUID, body: ReasonIn, ctx: Customs) -> ChargeRateOut:
    return ChargeRateOut.model_validate(service.withdraw_charge_rate(ctx, rate_id, body.reason))
