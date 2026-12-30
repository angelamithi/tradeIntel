"""Platform administration. Separate from tenant routes, on a database role without access to tenant rows."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Date, Select, func, select

from app.ai.models import AiUsage, PlatformSwitch
from app.api.deps import PlatformContext, PlatformDep
from app.core.errors import NotFound
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.access.schemas import ReasonIn
from app.domains.audit.models import PlatformAuditEvent
from app.domains.identity.models import User
from app.domains.identity.schemas import AnnouncementOut
from app.domains.leaving import service as leaving
from app.domains.leaving.models import Closure
from app.domains.platform import billing, health, service, support
from app.domains.platform.models import Announcement, Charge, Plan, SupportAccess
from app.domains.platform.schemas import (
    AnnouncementIn,
    ChargeIn,
    ChargeOut,
    ClosureOut,
    DeadEvent,
    HealthOut,
    HoldIn,
    PaidIn,
    PlanIn,
    PlanOut,
    PlanPut,
    PlatformAuditOut,
    PlatformOverview,
    PlatformTenantOut,
    RenewOwnerIn,
    SubscriptionPatch,
    SupportIn,
    SupportOut,
    SwitchIn,
    SwitchOut,
    TenantCreate,
)
from app.domains.tenancy.models import Subscription, Tenant, UsageCounter

router = APIRouter(prefix="/platform", tags=["platform"])
Paging = Annotated[PageParams, Depends(page_params)]


def _tenants() -> Select[Any]:
    def usage(metric: str) -> Any:
        return (
            select(UsageCounter.value)
            .where(UsageCounter.tenant_id == Tenant.id, UsageCounter.metric == metric)
            .correlate(Tenant)
            .scalar_subquery()
        )

    month = func.date_trunc("month", func.timezone("UTC", func.now())).cast(Date)
    tokens = (
        select(AiUsage.tokens)
        .where(AiUsage.tenant_id == Tenant.id, AiUsage.month == month)
        .correlate(Tenant)
        .scalar_subquery()
    )
    return (
        select(
            Tenant, Subscription, func.coalesce(usage("active_members"), 0),
            func.coalesce(usage("photo_bytes"), 0), func.coalesce(tokens, 0), Closure.status,
        )
        .join(Subscription, Subscription.tenant_id == Tenant.id)
        .outerjoin(Closure, Closure.tenant_id == Tenant.id)
    )  # fmt: skip


def _out(row: Any) -> PlatformTenantOut:
    t, sub, used, stored, tokens, closure = row
    return PlatformTenantOut(
        id=t.id,
        slug=t.slug,
        name=t.name,
        contact_email=t.contact_email,
        status=t.status,
        status_reason=t.status_reason,
        country_code=t.country_code,
        base_currency=t.base_currency,
        plan_code=sub.plan_code,
        seat_limit=sub.seat_limit,
        seats_used=used,
        storage_mb=sub.photo_quota_mb,
        storage_used_bytes=stored,
        ai_monthly_tokens=sub.ai_monthly_tokens,
        ai_tokens_used=tokens,
        modules_off=sub.modules_off,
        closure_status=closure,
        trial_ends_at=sub.trial_ends_at,
        subscription_version=sub.version,
        created_at=t.created_at,
    )


def _get(ctx: PlatformContext, tenant_id: UUID) -> PlatformTenantOut:
    row = ctx.db.execute(_tenants().where(Tenant.id == tenant_id)).one_or_none()
    if row is None:
        raise NotFound("Organisation not found")
    return _out(row)


@router.get("/overview")
def overview(ctx: PlatformDep) -> PlatformOverview:
    counts = {s: n for s, n in ctx.db.execute(select(Tenant.status, func.count()).group_by(Tenant.status))}
    members = ctx.db.execute(
        select(func.coalesce(func.sum(UsageCounter.value), 0)).where(UsageCounter.metric == "active_members")
    ).scalar_one()
    return PlatformOverview(tenants_by_status=counts, active_members=int(members))


@router.get("/tenants")
def list_tenants(
    ctx: PlatformDep,
    page: Paging,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status: Literal["trial", "active", "suspended", "closed"] | None = None,
) -> Page[PlatformTenantOut]:
    stmt = _tenants()
    if q:
        stmt = stmt.where(
            Tenant.name.icontains(q, autoescape=True) | Tenant.slug.icontains(q, autoescape=True)
        )
    if status:
        stmt = stmt.where(Tenant.status == status)
    return paginate(ctx.db, stmt, Tenant, page, _out)


@router.post("/tenants", status_code=201)
def create_tenant(body: TenantCreate, ctx: PlatformDep) -> PlatformTenantOut:
    return _get(ctx, service.provision_tenant(ctx.db, ctx.user_id, body))


@router.get("/tenants/{tenant_id}")
def get_tenant(tenant_id: UUID, ctx: PlatformDep) -> PlatformTenantOut:
    return _get(ctx, tenant_id)


@router.post("/tenants/{tenant_id}/suspend")
def suspend_tenant(tenant_id: UUID, body: ReasonIn, ctx: PlatformDep) -> PlatformTenantOut:
    service.set_status(ctx.db, ctx.user_id, tenant_id, "suspended", body.reason)
    return _get(ctx, tenant_id)


@router.post("/tenants/{tenant_id}/activate")
def activate_tenant(tenant_id: UUID, body: ReasonIn, ctx: PlatformDep) -> PlatformTenantOut:
    service.set_status(ctx.db, ctx.user_id, tenant_id, "active", body.reason)
    return _get(ctx, tenant_id)


@router.post("/tenants/{tenant_id}/close")
def close_tenant(tenant_id: UUID, body: ReasonIn, ctx: PlatformDep) -> PlatformTenantOut:
    service.set_status(ctx.db, ctx.user_id, tenant_id, "closed", body.reason)
    return _get(ctx, tenant_id)


@router.post("/tenants/{tenant_id}/renew-owner-invitation")
def renew_owner_invitation(tenant_id: UUID, body: RenewOwnerIn, ctx: PlatformDep) -> PlatformTenantOut:
    """Send the first owner a new link, if needed to a corrected address. Only while nobody has joined."""
    service.renew_owner_invitation(ctx.db, ctx.user_id, tenant_id, body.owner_email)
    return _get(ctx, tenant_id)


@router.put("/tenants/{tenant_id}/subscription")
def update_subscription(tenant_id: UUID, body: SubscriptionPatch, ctx: PlatformDep) -> PlatformTenantOut:
    billing.update_subscription(ctx.db, ctx.user_id, tenant_id, body)
    return _get(ctx, tenant_id)


@router.get("/switches")
def list_switches(ctx: PlatformDep) -> list[SwitchOut]:
    rows = ctx.db.execute(select(PlatformSwitch).order_by(PlatformSwitch.name)).scalars()
    return [SwitchOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/switches/{name}")
def set_switch(
    name: Literal["ai", "exports", "fiscal", "payments"], body: SwitchIn, ctx: PlatformDep
) -> list[SwitchOut]:
    """Stops or allows a feature for every organisation at once. Running AI requests stop at their next step."""
    service.set_switch(ctx.db, ctx.user_id, name, body.enabled, body.reason)
    return list_switches(ctx)


# --- Plans and charges ----------------------------------------------------------------------------------


@router.get("/plans")
def list_plans(ctx: PlatformDep) -> list[PlanOut]:
    rows = ctx.db.execute(select(Plan).order_by(Plan.is_active.desc(), Plan.created_at, Plan.code)).scalars()
    return [PlanOut.model_validate(r) for r in rows]


@router.post("/plans", status_code=201)
def create_plan(body: PlanIn, ctx: PlatformDep) -> PlanOut:
    return PlanOut.model_validate(billing.create_plan(ctx.db, ctx.user_id, body))


@router.put("/plans/{code}")
def update_plan(code: str, body: PlanPut, ctx: PlatformDep) -> PlanOut:
    """Counts for organisations that get the plan from now on. Those that have it keep what they have."""
    return PlanOut.model_validate(billing.update_plan(ctx.db, ctx.user_id, code, body))


@router.get("/charges")
def list_charges(
    ctx: PlatformDep, page: Paging, tenant_id: UUID | None = None, open_only: bool = False
) -> Page[ChargeOut]:
    stmt = select(Charge)
    if tenant_id:
        stmt = stmt.where(Charge.tenant_id == tenant_id)
    if open_only:
        stmt = stmt.where(Charge.status == "open")
    return paginate(ctx.db, stmt, Charge, page, lambda r: ChargeOut.model_validate(r[0]))


@router.post("/tenants/{tenant_id}/charges", status_code=201)
def create_charge(tenant_id: UUID, body: ChargeIn, ctx: PlatformDep) -> ChargeOut:
    """Writes down what is owed. Collects nothing."""
    return ChargeOut.model_validate(billing.create_charge(ctx.db, ctx.user_id, tenant_id, body))


@router.post("/charges/{charge_id}/paid")
def mark_charge_paid(charge_id: UUID, body: PaidIn, ctx: PlatformDep) -> ChargeOut:
    return ChargeOut.model_validate(billing.mark_paid(ctx.db, ctx.user_id, charge_id, body))


@router.post("/charges/{charge_id}/cancel")
def cancel_charge(charge_id: UUID, body: ReasonIn, ctx: PlatformDep) -> ChargeOut:
    return ChargeOut.model_validate(billing.cancel_charge(ctx.db, ctx.user_id, charge_id, body.reason))


# --- Support --------------------------------------------------------------------------------------------


def _support(ctx: PlatformContext, row: SupportAccess) -> SupportOut:
    out = SupportOut.model_validate(row)
    out.is_active = (
        row.status == "approved" and row.expires_at is not None and row.expires_at > datetime.now(UTC)
    )
    out.is_mine = row.user_id == ctx.user_id
    return out


@router.get("/support-access")
def list_support(ctx: PlatformDep, page: Paging, tenant_id: UUID | None = None) -> Page[SupportOut]:
    stmt = select(SupportAccess)
    if tenant_id:
        stmt = stmt.where(SupportAccess.tenant_id == tenant_id)
    return paginate(ctx.db, stmt, SupportAccess, page, lambda r: _support(ctx, r[0]))


@router.post("/tenants/{tenant_id}/support-access", status_code=201)
def ask_for_support(tenant_id: UUID, body: SupportIn, ctx: PlatformDep) -> SupportOut:
    """Asks the organisation. Its owner or administrator decides, and what is shown can only be read."""
    row = support.ask(ctx.db, ctx.user_id, tenant_id, body)
    ctx.db.refresh(row)
    return _support(ctx, row)


@router.post("/support-access/{access_id}/give-back", status_code=204)
def give_support_back(access_id: UUID, ctx: PlatformDep) -> None:
    support.give_back(ctx.db, ctx.user_id, access_id)


# --- Leaving --------------------------------------------------------------------------------------------


@router.get("/tenants/{tenant_id}/closure")
def get_closure(tenant_id: UUID, ctx: PlatformDep) -> ClosureOut | None:
    row = leaving.get_closure(ctx.db, tenant_id)
    return ClosureOut.model_validate(row) if row else None


@router.put("/tenants/{tenant_id}/closure/hold")
def hold_closure(tenant_id: UUID, body: HoldIn, ctx: PlatformDep) -> ClosureOut | None:
    """While it is on hold nothing is erased, for example because of a dispute or a legal duty."""
    leaving.set_hold(ctx.db, ctx.user_id, tenant_id, body.reason)
    return get_closure(tenant_id, ctx)


# --- Control centre -------------------------------------------------------------------------------------


@router.get("/health")
def get_health(ctx: PlatformDep) -> HealthOut:
    return health.overview(ctx.db)


@router.get("/dead-events")
def list_dead_events(ctx: PlatformDep) -> list[DeadEvent]:
    """Background work that was given up after several attempts."""
    return health.dead_events(ctx.db)


@router.post("/dead-events/{event_id}/retry", status_code=204)
def retry_dead_event(event_id: UUID, ctx: PlatformDep) -> None:
    health.retry_event(ctx.db, ctx.user_id, event_id)


@router.post("/tenants/{tenant_id}/end-sessions")
def end_tenant_sessions(tenant_id: UUID, body: ReasonIn, ctx: PlatformDep) -> dict[str, int]:
    """Signs out everyone who works in this organisation at the moment."""
    return {"ended": service.end_sessions(ctx.db, ctx.user_id, tenant_id, body.reason)}


@router.post("/end-all-sessions")
def end_all_sessions(body: ReasonIn, ctx: PlatformDep) -> dict[str, int]:
    """Signs out everyone but you. For a suspected theft of sessions."""
    return {"ended": service.end_sessions(ctx.db, ctx.user_id, None, body.reason)}


@router.get("/announcements")
def list_announcements(ctx: PlatformDep, page: Paging) -> Page[AnnouncementOut]:
    return paginate(
        ctx.db, select(Announcement), Announcement, page, lambda r: AnnouncementOut.model_validate(r[0])
    )


@router.post("/announcements", status_code=201)
def announce(body: AnnouncementIn, ctx: PlatformDep) -> AnnouncementOut:
    return AnnouncementOut.model_validate(service.announce(ctx.db, ctx.user_id, body))


@router.post("/announcements/{announcement_id}/end", status_code=204)
def end_announcement(announcement_id: UUID, ctx: PlatformDep) -> None:
    service.end_announcement(ctx.db, ctx.user_id, announcement_id)


@router.get("/audit-events")
def list_platform_audit(ctx: PlatformDep, page: Paging) -> Page[PlatformAuditOut]:
    stmt = select(PlatformAuditEvent, User.email).outerjoin(User, User.id == PlatformAuditEvent.actor_user_id)

    def convert(row: Any) -> PlatformAuditOut:
        e: PlatformAuditEvent = row[0]
        return PlatformAuditOut(
            id=e.id,
            created_at=e.created_at,
            actor_email=row[1],
            action=e.action,
            outcome=e.outcome,
            target_id=e.target_id,
            reason=e.reason,
            correlation_id=e.correlation_id,
            changes=e.changes,
        )

    return paginate(ctx.db, stmt, PlatformAuditEvent, page, convert)
