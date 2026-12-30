"""Plans, charges and what an organisation may use. Money is never collected here: a person enters what was
agreed and marks it as paid. A payment provider would be an adapter like those in `app/integrations`."""

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, Unprocessable
from app.domains.audit import service as audit
from app.domains.platform.models import Charge, Plan
from app.domains.platform.schemas import ChargeIn, PaidIn, PlanIn, PlanPut, SubscriptionPatch
from app.domains.platform.trail import audit_both
from app.domains.tenancy.models import Subscription, Tenant


def _today() -> date:
    return datetime.now(UTC).date()


def get_plan(db: Session, code: str) -> Plan:
    plan = db.get(Plan, code)
    if plan is None or not plan.is_active:
        raise Unprocessable("This plan does not exist or is no longer offered", code="unknown_plan")
    return plan


def create_plan(db: Session, actor: UUID, body: PlanIn) -> Plan:
    if db.get(Plan, body.code):
        raise Conflict("This code is taken", code="code_taken")
    row = Plan(**body.model_dump())
    db.add(row)
    db.flush()
    audit.record_platform(
        db, actor, "plan.created", target=("plan", body.code), changes=body.model_dump(mode="json")
    )
    return row


def update_plan(db: Session, actor: UUID, code: str, body: PlanPut) -> Plan:
    row = db.get(Plan, code, with_for_update=True, populate_existing=True)
    if row is None:
        raise NotFound("Plan not found", code="plan_not_found")
    if row.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    new = body.model_dump(exclude={"version"})
    changes = {k: [str(getattr(row, k)), str(v)] for k, v in new.items() if getattr(row, k) != v}
    for name, value in new.items():
        setattr(row, name, value)
    row.version += 1
    db.flush()
    audit.record_platform(db, actor, "plan.updated", target=("plan", code), changes=changes)
    return row


def update_subscription(db: Session, actor: UUID, tenant_id: UUID, body: SubscriptionPatch) -> None:
    """Members notice at their next request."""
    sub = db.execute(
        select(Subscription).where(Subscription.tenant_id == tenant_id).with_for_update()
    ).scalar_one_or_none()
    if sub is None:
        raise NotFound("Organisation not found")
    if sub.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    if body.plan_code != sub.plan_code:
        get_plan(db, body.plan_code)
    new = {
        "plan_code": body.plan_code, "seat_limit": body.seat_limit, "photo_quota_mb": body.storage_mb,
        "ai_monthly_tokens": body.ai_monthly_tokens, "modules_off": sorted(set(body.modules_off)),
    }  # fmt: skip
    changes: dict[str, object] = {k: [getattr(sub, k), v] for k, v in new.items() if getattr(sub, k) != v}
    for name, value in new.items():
        setattr(sub, name, value)
    sub.version += 1
    db.flush()
    if "modules_off" in changes:
        db.execute(
            update(Tenant)
            .where(Tenant.id == tenant_id)
            .values(authz_version=Tenant.authz_version + 1)
            .execution_options(synchronize_session=False)
        )
    audit_both(db, actor, tenant_id, "subscription.updated", changes)


def create_charge(db: Session, actor: UUID, tenant_id: UUID, body: ChargeIn) -> Charge:
    if db.get(Tenant, tenant_id) is None:
        raise NotFound("Organisation not found")
    # One at a time, so that numbers have no gaps and two people cannot charge the same month.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('platform.charges', 0))"))
    known = select(Charge.number).where(
        Charge.tenant_id == tenant_id, Charge.status != "cancelled",
        Charge.period_from <= body.period_to, Charge.period_to >= body.period_from,
    )  # fmt: skip
    if number := db.execute(known.limit(1)).scalar_one_or_none():
        raise Conflict(f"{number} covers a part of these days already", code="period_charged")
    year = _today().year
    count = db.execute(
        select(func.count()).select_from(Charge).where(Charge.number.startswith(f"TI-{year}-"))
    ).scalar_one()
    row = Charge(
        id=uuid4(), tenant_id=tenant_id, number=f"TI-{year}-{count + 1:05d}", status="open",
        **body.model_dump(),
    )  # fmt: skip
    db.add(row)
    db.flush()
    db.refresh(row)
    audit_both(
        db, actor, tenant_id, "charge.created",
        {"number": row.number, "amount": str(row.amount), "currency": row.currency},
    )  # fmt: skip
    return row


def _lock_charge(db: Session, charge_id: UUID) -> Charge:
    row = db.get(Charge, charge_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise NotFound("Charge not found", code="charge_not_found")
    if row.status != "open":
        raise Conflict(f"This charge is {row.status}", code="invalid_transition")
    return row


def mark_paid(db: Session, actor: UUID, charge_id: UUID, body: PaidIn) -> Charge:
    row = _lock_charge(db, charge_id)
    if body.paid_on > _today():
        raise Unprocessable("The date is in the future", code="future_date")
    row.status, row.paid_on, row.reference = "paid", body.paid_on, body.reference
    db.flush()
    audit_both(db, actor, row.tenant_id, "charge.paid", {"number": row.number})
    return row


def cancel_charge(db: Session, actor: UUID, charge_id: UUID, reason: str) -> Charge:
    row = _lock_charge(db, charge_id)
    row.status = "cancelled"
    db.flush()
    audit_both(db, actor, row.tenant_id, "charge.cancelled", {"number": row.number}, reason)
    return row
