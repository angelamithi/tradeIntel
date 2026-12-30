"""Support looks into an organisation only when somebody there allowed it, for named parts and some hours."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, PermissionDenied
from app.core.outbox import publish
from app.domains.audit import service as audit
from app.domains.identity.models import User
from app.domains.platform.models import SupportAccess
from app.domains.platform.schemas import SupportIn
from app.domains.platform.trail import audit_both
from app.domains.tenancy.models import USABLE_STATUSES, Tenant
from app.security.authz import TenantContext


def _now() -> datetime:
    return datetime.now(UTC)


def _expire(db: Session, tenant_id: UUID) -> None:
    """So that a new request is possible after the last one ran out."""
    db.execute(
        update(SupportAccess)
        .where(
            SupportAccess.tenant_id == tenant_id,
            SupportAccess.status == "approved",
            SupportAccess.expires_at <= _now(),
        )
        .values(status="ended", ended_at=SupportAccess.expires_at)
        .execution_options(synchronize_session=False)
    )


def ask(db: Session, actor: UUID, tenant_id: UUID, body: SupportIn) -> SupportAccess:
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise NotFound("Organisation not found")
    if tenant.status not in USABLE_STATUSES:
        raise Conflict("This organisation is not active", code="invalid_transition")
    _expire(db, tenant_id)
    open_ = select(SupportAccess.id).where(
        SupportAccess.tenant_id == tenant_id, SupportAccess.user_id == actor,
        SupportAccess.status.in_(("requested", "approved")),
    )  # fmt: skip
    if db.execute(open_).first():
        raise Conflict("You asked already", code="already_requested")
    name = db.execute(select(User.full_name).where(User.id == actor)).scalar_one()
    row = SupportAccess(
        id=uuid4(), tenant_id=tenant_id, user_id=actor, user_name=name, reason=body.reason,
        areas=sorted(set(body.areas)), hours=body.hours, status="requested",
    )  # fmt: skip
    db.add(row)
    db.flush()
    publish(db, "support.requested", tenant_id, access_id=row.id)
    audit_both(
        db, actor, tenant_id, "support.requested", {"areas": row.areas, "hours": row.hours}, body.reason
    )
    return row


def _lock(db: Session, access_id: UUID, tenant_id: UUID | None = None) -> SupportAccess:
    stmt = select(SupportAccess).where(SupportAccess.id == access_id)
    if tenant_id:
        stmt = stmt.where(SupportAccess.tenant_id == tenant_id)
    row = db.execute(stmt.with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if row is None:
        raise NotFound("Request not found", code="support_not_found")
    return row


def decide(ctx: TenantContext, access_id: UUID, *, approve: bool, areas: Sequence[str] | None) -> None:
    """The organisation may give less than was asked for, never more."""
    row = _lock(ctx.db, access_id, ctx.tenant_id)
    if row.status != "requested":
        raise Conflict(f"This request is already {row.status}", code="invalid_transition")
    if approve and row.user_id == ctx.user_id:
        raise PermissionDenied("Somebody else has to decide about this", code="self_approval")
    row.decided_by, row.decided_at = ctx.user_id, _now()
    if approve:
        if areas is not None:
            if not set(areas) <= set(row.areas) or not areas:
                raise Conflict("Only parts that were asked for can be shown", code="not_requested")
            row.areas = sorted(set(areas))
        row.status, row.expires_at = "approved", _now() + timedelta(hours=row.hours)
    else:
        row.status, row.ended_at = "refused", _now()
    ctx.db.flush()
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, f"support.{row.status}", target=("support_access", row.id),
        changes={"person": row.user_name, "areas": row.areas, "hours": row.hours},
    )  # fmt: skip


def end(ctx: TenantContext, access_id: UUID) -> None:
    """Works at once: every request looks at this row."""
    row = _lock(ctx.db, access_id, ctx.tenant_id)
    if row.status != "approved":
        raise Conflict(f"This access is {row.status}", code="invalid_transition")
    row.status, row.ended_at = "ended", _now()
    ctx.db.flush()
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "support.ended", target=("support_access", row.id),
        changes={"person": row.user_name},
    )  # fmt: skip


def give_back(db: Session, actor: UUID, access_id: UUID) -> None:
    row = _lock(db, access_id)
    if row.user_id != actor or row.status not in ("requested", "approved"):
        raise Conflict("There is nothing to give back", code="invalid_transition")
    row.status, row.ended_at = "ended", _now()
    db.flush()
    audit_both(db, actor, row.tenant_id, "support.ended", {"person": row.user_name})
