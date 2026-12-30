"""Tenant provisioning and lifecycle. Runs as ti_platform, which cannot read tenant business rows."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from app.ai.models import PlatformSwitch
from app.core.config import get_settings
from app.core.db import uow
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.outbox import publish
from app.domains.access.models import Invitation, InvitationRole, Role
from app.domains.audit import service as audit
from app.domains.identity.models import UserSession
from app.domains.leaving import service as leaving
from app.domains.platform import billing
from app.domains.platform.models import Announcement
from app.domains.platform.schemas import AnnouncementIn, TenantCreate
from app.domains.platform.trail import audit_both
from app.domains.tenancy.models import USABLE_STATUSES, Subscription, Tenant, UsageCounter
from app.security import sessions
from app.security.permissions import OWNER, SYSTEM_ROLES


def provision_tenant(db: Session, actor: UUID, body: TenantCreate) -> UUID:
    """Create the tenant, its default roles, its subscription and the owner's invitation atomically."""
    if db.execute(select(Tenant.id).where(Tenant.slug == body.slug)).first():
        raise Conflict("This short name is taken", code="duplicate_slug")
    plan = billing.get_plan(db, body.plan_code)
    seats = body.seat_limit or plan.seat_limit
    tenant_id = uuid4()
    now = datetime.now(UTC)
    db.execute(
        insert(Tenant).values(
            id=tenant_id,
            slug=body.slug,
            name=body.name,
            contact_email=body.owner_email,
            status="trial" if body.trial_days else "active",
            country_code=body.country_code,
            base_currency=body.base_currency,
            timezone=body.timezone,
        )
    )
    db.execute(
        insert(Subscription).values(
            tenant_id=tenant_id,
            plan_code=plan.code,
            seat_limit=seats,
            photo_quota_mb=plan.storage_mb,
            ai_monthly_tokens=plan.ai_monthly_tokens,
            modules_off=plan.modules_off,
            trial_ends_at=now + timedelta(days=body.trial_days) if body.trial_days else None,
        )
    )
    db.execute(insert(UsageCounter).values(tenant_id=tenant_id, metric="active_members", value=0))
    role_ids = {r.key: uuid4() for r in SYSTEM_ROLES}
    db.execute(
        insert(Role),
        [
            {
                "id": role_ids[r.key],
                "tenant_id": tenant_id,
                "name": r.name,
                "description": r.description,
                "system_key": r.key,
            }
            for r in SYSTEM_ROLES
        ],
    )
    invitation_id = uuid4()
    db.execute(
        insert(Invitation).values(
            id=invitation_id,
            tenant_id=tenant_id,
            email=body.owner_email,
            status="pending",
            expires_at=now + timedelta(hours=get_settings().invitation_ttl_hours),
            invited_by_user_id=actor,
        )
    )
    db.execute(
        insert(InvitationRole).values(
            tenant_id=tenant_id,
            invitation_id=invitation_id,
            role_id=role_ids[OWNER],
            scope_type="tenant",
            branch_id=None,
        )
    )
    publish(db, "invitation.send", tenant_id, invitation_id=invitation_id)
    audit_both(db, actor, tenant_id, "tenant.provisioned", {"plan": plan.code, "seats": seats})
    return tenant_id


_TRANSITIONS = {
    "suspended": {"trial", "active"},
    "active": {"trial", "suspended", "closed"},  # Closed: only until its records are erased
    "closed": {"trial", "active", "suspended"},
}


def set_status(db: Session, actor: UUID, tenant_id: UUID, status: str, reason: str) -> None:
    tenant = db.execute(select(Tenant).where(Tenant.id == tenant_id).with_for_update()).scalar_one_or_none()
    if tenant is None:
        raise NotFound("Organisation not found")
    if tenant.status not in _TRANSITIONS[status]:
        raise Conflict(
            f"An organisation that is {tenant.status} cannot become {status}", code="invalid_transition"
        )
    if status == "closed":
        leaving.mark_closed(db, actor, tenant_id, reason)
    elif tenant.status == "closed":
        leaving.reopen(db, tenant_id)
    before, tenant.status, tenant.status_reason = tenant.status, status, reason
    db.flush()
    audit_both(db, actor, tenant_id, f"tenant.{status}", {"status": [before, status]}, reason)


def renew_owner_invitation(db: Session, actor: UUID, tenant_id: UUID, email: str) -> None:
    """Record the address and leave the rest to the worker, because ti_platform cannot touch invitations."""
    tenant = db.execute(select(Tenant).where(Tenant.id == tenant_id).with_for_update()).scalar_one_or_none()
    if tenant is None:
        raise NotFound("Organisation not found")
    members = db.get(UsageCounter, (tenant_id, "active_members"))
    if members is not None and members.value > 0:
        raise Conflict("Someone has already joined. Its owner manages invitations", code="tenant_in_use")
    if tenant.status not in USABLE_STATUSES:
        raise Conflict("This organisation is not active", code="invalid_transition")
    tenant.contact_email = email
    db.flush()
    publish(db, "owner_invitation.renew", tenant_id)
    audit_both(db, actor, tenant_id, "tenant.owner_invitation_renewed", {})


def expire_trials(db: Session) -> int:
    """Suspend organisations whose trial has ended. A platform administrator can activate them again."""
    ended = db.execute(
        select(Tenant)
        .join(Subscription, Subscription.tenant_id == Tenant.id)
        .where(Tenant.status == "trial", Subscription.trial_ends_at < func.now())
        .with_for_update(of=Tenant, skip_locked=True)
        .limit(200)
    ).scalars()
    count = 0
    for tenant in ended:
        tenant.status, tenant.status_reason = "suspended", "Trial ended"
        db.flush()
        audit_both(db, None, tenant.id, "tenant.suspended", {"status": ["trial", "suspended"]}, "Trial ended")
        count += 1
    return count


def set_switch(db: Session, actor: UUID, name: str, enabled: bool, reason: str) -> None:
    row = db.execute(select(PlatformSwitch).where(PlatformSwitch.name == name).with_for_update()).scalar_one()
    before, row.enabled, row.reason, row.changed_by = row.enabled, enabled, reason, actor
    db.flush()
    audit.record_platform(
        db,
        actor,
        "switch.changed",
        target=("switch", name),
        changes={"enabled": [before, enabled]},
        reason=reason,
    )


def announce(db: Session, actor: UUID, body: AnnouncementIn) -> Announcement:
    now = datetime.now(UTC)
    row = Announcement(
        id=uuid4(), severity=body.severity, message=body.message, starts_at=now, ends_at=body.ends_at,
        created_by=actor,
    )  # fmt: skip
    if body.ends_at and body.ends_at <= now:
        raise Unprocessable("Choose an end in the future", code="end_in_past")
    db.add(row)
    db.flush()
    db.refresh(row)
    audit.record_platform(
        db, actor, "announcement.published", target=("announcement", row.id),
        changes={"severity": body.severity, "message": body.message},
    )  # fmt: skip
    return row


def end_announcement(db: Session, actor: UUID, announcement_id: UUID) -> None:
    row = db.get(Announcement, announcement_id, with_for_update=True, populate_existing=True)
    now = datetime.now(UTC)
    if row is None:
        raise NotFound("Announcement not found", code="announcement_not_found")
    if row.ends_at and row.ends_at <= now:
        raise Conflict("This announcement has ended already", code="invalid_transition")
    row.ends_at = now
    db.flush()
    audit.record_platform(db, actor, "announcement.ended", target=("announcement", row.id))


def end_sessions(db: Session, actor: UUID, tenant_id: UUID | None, reason: str) -> int:
    """Signs people out: everyone who works in one organisation now, or everyone but the person who asks.

    Sessions belong to the identity plane, so this uses a transaction of its own there. It comes last, when
    nothing here can fail any more.
    """
    if tenant_id and db.get(Tenant, tenant_id) is None:
        raise NotFound("Organisation not found")
    if tenant_id:
        audit_both(db, actor, tenant_id, "sessions.ended", {}, reason)
    else:
        audit.record_platform(db, actor, "sessions.ended", target=("platform", "all"), reason=reason)
    db.flush()
    with uow("auth") as identity:
        stmt = (
            update(UserSession)
            .where(UserSession.revoked_at.is_(None))
            .values(revoked_at=func.now(), revoked_reason="ended_by_platform")
            .returning(UserSession.id)
            .execution_options(synchronize_session=False)
        )
        if tenant_id:
            stmt = stmt.where(UserSession.active_tenant_id == tenant_id)
        else:
            stmt = stmt.where(UserSession.user_id != actor)
        ids = list(identity.execute(stmt).scalars())
        sessions.drop(ids)
    return len(ids)
