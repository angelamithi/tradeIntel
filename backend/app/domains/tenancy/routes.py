from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select

from app.ai.models import AiUsage
from app.api.deps import require
from app.core import idempotency
from app.core.idempotency import IdempotencyKey
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.platform import support
from app.domains.platform.models import Charge, Plan, SupportAccess
from app.domains.platform.schemas import ChargeOut, SupportDecision, SupportOut
from app.domains.tenancy import service
from app.domains.tenancy.models import Branch, Subscription, UsageCounter
from app.domains.tenancy.schemas import (
    BranchIn,
    BranchOut,
    BranchPatch,
    SubscriptionOut,
    TenantOut,
    TenantPatch,
)
from app.security.authz import TenantContext

router = APIRouter()


@router.get("/tenants/current", tags=["tenants"])
def get_tenant(ctx: Annotated[TenantContext, require("tenant:read_own")]) -> TenantOut:
    return TenantOut.model_validate(ctx.tenant)


@router.patch("/tenants/current", tags=["tenants"])
def update_tenant(body: TenantPatch, ctx: Annotated[TenantContext, require("tenant:update")]) -> TenantOut:
    service.update_tenant(ctx, body)
    return TenantOut.model_validate(ctx.tenant)


@router.get("/tenants/current/subscription", tags=["tenants"])
def get_subscription(ctx: Annotated[TenantContext, require("subscription:read_own")]) -> SubscriptionOut:
    sub = ctx.db.get_one(Subscription, ctx.tenant_id)
    stored = ctx.db.get(UsageCounter, (ctx.tenant_id, "photo_bytes"))
    tokens = ctx.db.get(AiUsage, (ctx.tenant_id, datetime.now(UTC).date().replace(day=1)))
    overdue = ctx.db.execute(
        select(func.count()).select_from(Charge).where(
            Charge.tenant_id == ctx.tenant_id, Charge.status == "open", Charge.due_on < datetime.now(UTC).date()
        )
    ).scalar_one()  # fmt: skip
    return SubscriptionOut(
        plan_code=sub.plan_code, plan_name=ctx.db.get_one(Plan, sub.plan_code).name, seat_limit=sub.seat_limit,
        seats_used=service.active_member_count(ctx.db, ctx.tenant_id), storage_mb=sub.photo_quota_mb,
        storage_used_bytes=stored.value if stored else 0, ai_monthly_tokens=sub.ai_monthly_tokens,
        ai_tokens_used=tokens.tokens if tokens else 0, modules_off=sub.modules_off,
        trial_ends_at=sub.trial_ends_at, charges_overdue=overdue,
    )  # fmt: skip


@router.get("/tenants/current/charges", tags=["tenants"])
def list_own_charges(
    ctx: Annotated[TenantContext, require("subscription:read_own")],
    page: Annotated[PageParams, Depends(page_params)],
) -> Page[ChargeOut]:
    """What the organisation owes for TradeIntel."""
    stmt = select(Charge).where(Charge.tenant_id == ctx.tenant_id)
    return paginate(ctx.db, stmt, Charge, page, lambda r: ChargeOut.model_validate(r[0]))


Approve = Annotated[TenantContext, require("support:approve")]


@router.get("/support-access", tags=["support"])
def list_support_access(ctx: Approve, page: Annotated[PageParams, Depends(page_params)]) -> Page[SupportOut]:
    """Who from TradeIntel asked to look, who may, and who could before."""

    def convert(row: Any) -> SupportOut:
        out = SupportOut.model_validate(row[0])
        out.is_active = out.status == "approved" and bool(
            out.expires_at and out.expires_at > datetime.now(UTC)
        )
        return out

    stmt = select(SupportAccess).where(SupportAccess.tenant_id == ctx.tenant_id)
    return paginate(ctx.db, stmt, SupportAccess, page, convert)


@router.post("/support-access/{access_id}/approve", status_code=204, tags=["support"])
def approve_support(access_id: UUID, body: SupportDecision, ctx: Approve) -> None:
    support.decide(ctx, access_id, approve=True, areas=body.areas)


@router.post("/support-access/{access_id}/refuse", status_code=204, tags=["support"])
def refuse_support(access_id: UUID, ctx: Approve) -> None:
    support.decide(ctx, access_id, approve=False, areas=None)


@router.post("/support-access/{access_id}/end", status_code=204, tags=["support"])
def end_support(access_id: UUID, ctx: Approve) -> None:
    support.end(ctx, access_id)


@router.get("/branches", tags=["branches"])
def list_branches(
    ctx: Annotated[TenantContext, require("branch:read_all")],
    page: Annotated[PageParams, Depends(page_params)],
    include_inactive: bool = True,
) -> Page[BranchOut]:
    stmt = select(Branch).where(Branch.tenant_id == ctx.tenant_id)
    if (visible := ctx.grants.branch_filter("branch:read_all")) is not None:
        stmt = stmt.where(Branch.id.in_(visible))
    if not include_inactive:
        stmt = stmt.where(Branch.is_active)
    return paginate(ctx.db, stmt, Branch, page, lambda r: BranchOut.model_validate(r[0]))


@router.post("/branches", status_code=201, tags=["branches"])
def create_branch(
    body: BranchIn,
    response: Response,
    ctx: Annotated[TenantContext, require("branch:create")],
    key: IdempotencyKey = None,
) -> BranchOut:
    return idempotency.run(
        ctx.db,
        response,
        key=key,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        operation="POST /branches",
        body=body,
        model=BranchOut,
        action=lambda: BranchOut.model_validate(service.create_branch(ctx, body)),
    )


@router.patch("/branches/{branch_id}", tags=["branches"])
def update_branch(
    branch_id: UUID, body: BranchPatch, ctx: Annotated[TenantContext, require("branch:update")]
) -> BranchOut:
    return BranchOut.model_validate(service.update_branch(ctx, branch_id, body))
