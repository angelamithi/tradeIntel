from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, Unprocessable
from app.domains.access.models import Invitation, Membership
from app.domains.accounting.models import AccountingSettings
from app.domains.audit import service as audit
from app.domains.catalogue.models import ExchangeRate
from app.domains.imports.models import CostComponent, LandedCost
from app.domains.inventory.models import StockBatch
from app.domains.opportunities.models import ScoringSetup
from app.domains.purchasing.models import SupplierPayment
from app.domains.research.models import Observation
from app.domains.sales.models import Price
from app.domains.sourcing.models import SupplierQuote
from app.domains.tenancy.models import Branch, Subscription, UsageCounter
from app.domains.tenancy.schemas import BranchIn, BranchPatch, TenantPatch
from app.security.authz import TenantContext


def active_member_count(db: Session, tenant_id: UUID) -> int:
    return db.execute(
        select(func.count())
        .select_from(Membership)
        .where(Membership.tenant_id == tenant_id, Membership.status == "active")
    ).scalar_one()


def refresh_seat_usage(db: Session, tenant_id: UUID) -> None:
    """Recount instead of incrementing, so the counter cannot drift. Call with the tenant row locked."""
    db.flush()
    value = active_member_count(db, tenant_id)
    stmt = insert(UsageCounter).values(tenant_id=tenant_id, metric="active_members", value=value)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["tenant_id", "metric"], set_={"value": value, "updated_at": func.now()}
        )
    )


def ensure_seat(db: Session, tenant_id: UUID, *, count_pending: bool) -> None:
    limit = db.execute(
        select(Subscription.seat_limit).where(Subscription.tenant_id == tenant_id)
    ).scalar_one()
    used = active_member_count(db, tenant_id)
    if count_pending:
        used += db.execute(
            select(func.count())
            .select_from(Invitation)
            .where(
                Invitation.tenant_id == tenant_id,
                Invitation.status == "pending",
                Invitation.expires_at > func.now(),
            )
        ).scalar_one()
    if used >= limit:
        raise Conflict(f"All {limit} seats on this plan are in use", code="seat_limit_reached")


def apply_changes(target: object, changes: dict[str, object]) -> dict[str, list[object]]:
    """Set changed attributes and return {field: [old, new]} for the audit trail."""
    diff: dict[str, list[object]] = {}
    for name, new in changes.items():
        old = getattr(target, name)
        if old != new:
            diff[name] = [old, new]
            setattr(target, name, new)
    return diff


def _has_amounts(ctx: TenantContext) -> bool:
    """Whether something is stored that would mean something else in another base currency."""
    tables = (
        Observation,
        SupplierQuote,
        ExchangeRate,
        ScoringSetup,
        SupplierPayment,
        CostComponent,
        LandedCost,
        StockBatch,
        Price,
        AccountingSettings,
    )
    return any(_has(ctx, t) for t in tables)


def _has(ctx: TenantContext, table: Any) -> bool:
    stmt = select(1).select_from(table).where(table.tenant_id == ctx.tenant_id).limit(1)
    return ctx.db.execute(stmt).first() is not None


def update_tenant(ctx: TenantContext, body: TenantPatch) -> None:
    ctx.lock_access()  # Locks the row, so the version check below cannot race.
    ctx.db.refresh(ctx.tenant)
    if ctx.tenant.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    if body.base_currency not in (None, ctx.tenant.base_currency) and _has_amounts(ctx):
        raise Conflict(
            "Prices, offers or amounts are already recorded in this currency, so it can no longer be changed",
            code="base_currency_in_use",
        )
    if body.stock_costing not in (None, ctx.tenant.stock_costing) and _has(ctx, StockBatch):
        # A posting holds a shared lock on this row, so none can slip in between.
        raise Conflict(
            "Stock is already valued with this method, so it can no longer be changed",
            code="stock_costing_in_use",
        )
    diff = apply_changes(ctx.tenant, body.model_dump(exclude_unset=True, exclude={"version"}))
    if diff:
        ctx.tenant.version += 1
        audit.record(
            ctx.db,
            ctx.tenant_id,
            ctx.user_id,
            "tenant.updated",
            target=("tenant", ctx.tenant_id),
            changes=diff,
        )


def create_branch(ctx: TenantContext, body: BranchIn) -> Branch:
    exists = select(Branch.id).where(Branch.tenant_id == ctx.tenant_id, Branch.code == body.code)
    if ctx.db.execute(exists).first():
        raise Conflict("A branch with this code already exists", code="duplicate_code")
    branch = Branch(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(branch)
    ctx.db.flush()
    ctx.db.refresh(branch)
    audit.record(
        ctx.db,
        ctx.tenant_id,
        ctx.user_id,
        "branch.created",
        target=("branch", branch.id),
        changes=body.model_dump(),
    )
    return branch


def update_branch(ctx: TenantContext, branch_id: UUID, body: BranchPatch) -> Branch:
    branch = ctx.db.execute(
        select(Branch).where(Branch.tenant_id == ctx.tenant_id, Branch.id == branch_id).with_for_update()
    ).scalar_one_or_none()
    # A branch the caller may not even view is reported as missing.
    if branch is None or not (
        ctx.grants.has("branch:read_all", branch_id) or ctx.grants.has("branch:update", branch_id)
    ):
        raise NotFound("Branch not found")
    ctx.check("branch:update", branch_id)
    if branch.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    diff = apply_changes(branch, body.model_dump(exclude_unset=True, exclude={"version"}))
    if not diff:
        raise Unprocessable("Nothing to change", code="no_changes")
    branch.version += 1
    ctx.db.flush()
    ctx.db.refresh(branch)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "branch.updated", target=("branch", branch.id), changes=diff
    )
    return branch
