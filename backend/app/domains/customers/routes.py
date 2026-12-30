from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select

from app.api.deps import require
from app.core import idempotency
from app.core.idempotency import IdempotencyKey
from app.core.pagination import Page, PageParams, fetch_page, page_params, paginate
from app.domains.access.models import Membership
from app.domains.customers import service
from app.domains.customers.merge import merge
from app.domains.customers.models import Assignment, Customer, FollowUp
from app.domains.customers.schemas import (
    ContactsPut,
    CustomerAssignmentIn,
    CustomerAssignmentOut,
    CustomerIn,
    CustomerOut,
    CustomerPatch,
    FollowUpDone,
    FollowUpIn,
    FollowUpOut,
    MergeIn,
)
from app.domains.identity.models import User
from app.security.authz import TenantContext

router = APIRouter(tags=["customers"])
Read = Annotated[TenantContext, require("customer:read_own", "customer:read_all")]
Update = Annotated[TenantContext, require("customer:update")]
Paging = Annotated[PageParams, Depends(page_params)]


@router.get("/customers")
def list_customers(
    ctx: Read,
    page: Paging,
    q: Annotated[str | None, Query(max_length=100)] = None,
    town: Annotated[str | None, Query(max_length=120)] = None,
    include_archived: bool = False,
) -> Page[CustomerOut]:
    stmt = select(Customer).where(Customer.tenant_id == ctx.tenant_id, service.visible(ctx))
    if not include_archived:
        stmt = stmt.where(Customer.status != "archived")
    if q:
        stmt = stmt.where(Customer.name.icontains(q, autoescape=True))
    if town:
        stmt = stmt.where(func.lower(Customer.town) == town.lower())
    customers, cursor = fetch_page(ctx.db, stmt, Customer, page)
    return Page(items=service.to_out(ctx, [r[0] for r in customers]), next_cursor=cursor)


@router.post("/customers", status_code=201)
def create_customer(
    body: CustomerIn,
    response: Response,
    ctx: Annotated[TenantContext, require("customer:create")],
    key: IdempotencyKey = None,
) -> CustomerOut:
    """Answers 409 `similar_customer` with candidates unless `confirm_similar` is set."""
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation="POST /customers",
        body=body, model=CustomerOut, action=lambda: service.to_out(ctx, [service.create_customer(ctx, body)])[0],
    )  # fmt: skip


@router.get("/customers/{customer_id}")
def get_customer(customer_id: UUID, ctx: Read) -> CustomerOut:
    return service.to_out(ctx, [service.get_customer(ctx, customer_id)])[0]


@router.patch("/customers/{customer_id}")
def update_customer(customer_id: UUID, body: CustomerPatch, ctx: Update) -> CustomerOut:
    return service.to_out(ctx, [service.update_customer(ctx, customer_id, body)])[0]


@router.post("/customers/{customer_id}/merge")
def merge_customer(
    customer_id: UUID, body: MergeIn, ctx: Annotated[TenantContext, require("customer:read_all")]
) -> CustomerOut:
    """This one was recorded twice. Everything moves to `into_id`, which is returned."""
    return service.to_out(ctx, [merge(ctx, customer_id, body.into_id)])[0]


@router.put("/customers/{customer_id}/contacts")
def set_contacts(customer_id: UUID, body: ContactsPut, ctx: Update) -> CustomerOut:
    return service.to_out(ctx, [service.set_contacts(ctx, customer_id, body.contacts)])[0]


def _assignments(ctx: TenantContext) -> Any:
    return (
        select(Assignment, User.full_name, Customer.name)
        .join(
            Membership,
            (Membership.tenant_id == Assignment.tenant_id) & (Membership.id == Assignment.membership_id),
        )
        .join(User, User.id == Membership.user_id)
        .outerjoin(
            Customer, (Customer.tenant_id == Assignment.tenant_id) & (Customer.id == Assignment.customer_id)
        )
        .where(Assignment.tenant_id == ctx.tenant_id)
    )


def _assignment(row: Any) -> CustomerAssignmentOut:
    a, member_name, customer_name = row
    return CustomerAssignmentOut(
        id=a.id, membership_id=a.membership_id, member_name=member_name, customer_id=a.customer_id,
        customer_name=customer_name, town=a.town, ended_at=a.ended_at, created_at=a.created_at,
    )  # fmt: skip


@router.get("/assignments")
def list_assignments(
    ctx: Annotated[TenantContext, require("assignment:read_all")],
    page: Paging,
    membership_id: UUID | None = None,
    include_ended: bool = False,
) -> Page[CustomerAssignmentOut]:
    stmt = _assignments(ctx)
    if membership_id:
        stmt = stmt.where(Assignment.membership_id == membership_id)
    if not include_ended:
        stmt = stmt.where(Assignment.ended_at.is_(None))
    return paginate(ctx.db, stmt, Assignment, page, _assignment)


@router.post("/assignments", status_code=201)
def create_assignment(
    body: CustomerAssignmentIn, ctx: Annotated[TenantContext, require("assignment:manage")]
) -> CustomerAssignmentOut:
    new_id = service.assign(ctx, body)
    return _assignment(ctx.db.execute(_assignments(ctx).where(Assignment.id == new_id)).one())


@router.post("/assignments/{assignment_id}/end", status_code=204)
def end_assignment(assignment_id: UUID, ctx: Annotated[TenantContext, require("assignment:manage")]) -> None:
    service.end_assignment(ctx, assignment_id)


@router.get("/follow-ups")
def list_follow_ups(ctx: Read, mine: bool = True, open_only: bool = True) -> list[FollowUpOut]:
    """Up to 200, the most urgent first. Others' follow-ups appear only for customers the caller may see."""
    stmt = (
        select(FollowUp, Customer.name, User.full_name)
        .join(Customer, (Customer.tenant_id == FollowUp.tenant_id) & (Customer.id == FollowUp.customer_id))
        .join(
            Membership,
            (Membership.tenant_id == FollowUp.tenant_id) & (Membership.id == FollowUp.membership_id),
        )
        .join(User, User.id == Membership.user_id)
        .where(FollowUp.tenant_id == ctx.tenant_id, service.visible(ctx))
        .order_by(FollowUp.due_on, FollowUp.id)
        .limit(200)
    )
    if mine:
        stmt = stmt.where(FollowUp.membership_id == ctx.membership_id)
    if open_only:
        stmt = stmt.where(FollowUp.done_at.is_(None))
    return [_follow_up(r) for r in ctx.db.execute(stmt)]


def _follow_up(row: Any) -> FollowUpOut:
    f, customer_name, member_name = row
    return FollowUpOut(
        id=f.id, customer_id=f.customer_id, customer_name=customer_name, member_name=member_name,
        due_on=f.due_on, note=f.note, done_at=f.done_at, outcome=f.outcome,
    )  # fmt: skip


@router.post("/follow-ups", status_code=201)
def add_follow_up(body: FollowUpIn, ctx: Update) -> dict[str, UUID]:
    return {"id": service.add_follow_up(ctx, body)}


@router.post("/follow-ups/{follow_up_id}/finish", status_code=204)
def finish_follow_up(follow_up_id: UUID, body: FollowUpDone, ctx: Update) -> None:
    service.finish_follow_up(ctx, follow_up_id, body.outcome)
