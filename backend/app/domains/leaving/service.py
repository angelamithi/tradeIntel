"""Taking the records away, closing and erasing. Erasing itself is an operator's command, see `erase.py`."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import uow
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.outbox import publish
from app.domains.audit import service as audit
from app.domains.identity.service import confirm_password
from app.domains.leaving.models import Closure, ExportChunk, TenantExport
from app.domains.leaving.schemas import ClosingIn, ExportIn
from app.domains.platform.trail import audit_both
from app.domains.tenancy.models import USABLE_STATUSES, Tenant
from app.security.authz import TenantContext

PER_DAY = 3
STUCK = timedelta(hours=3)


def _now() -> datetime:
    return datetime.now(UTC)


def _step_up(ctx: TenantContext, password: str) -> None:
    """A stolen session is not enough to take or end everything."""
    with uow("auth", user_id=ctx.user_id) as db:
        confirm_password(db, ctx.user_id, password)


def request_export(ctx: TenantContext, body: ExportIn) -> TenantExport:
    _step_up(ctx, body.password)
    ctx.db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"export:{ctx.tenant_id}", 0))))
    recent, running = ctx.db.execute(
        select(
            func.count().filter(TenantExport.created_at > _now() - timedelta(days=1)),
            func.count().filter(TenantExport.status.in_(("queued", "running"))),
        ).where(TenantExport.tenant_id == ctx.tenant_id)
    ).one()
    if running:
        raise Conflict("A copy is being made already", code="export_running")
    if recent >= PER_DAY:
        raise Conflict(f"At most {PER_DAY} copies a day", code="too_many_exports")
    row = TenantExport(
        id=uuid4(), tenant_id=ctx.tenant_id, requested_by=ctx.user_id, with_files=body.with_files, status="queued"
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    ctx.db.refresh(row)
    publish(ctx.db, "export.requested", ctx.tenant_id, export_id=row.id)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "tenant_export.requested", target=("tenant_export", row.id),
        changes={"with_files": body.with_files},
    )  # fmt: skip
    return row


def open_export(ctx: TenantContext, export_id: UUID) -> TenantExport:
    row = ctx.db.execute(
        select(TenantExport).where(TenantExport.tenant_id == ctx.tenant_id, TenantExport.id == export_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Copy not found", code="export_not_found")
    if row.status != "ready" or row.expires_at is None or row.expires_at <= _now():
        raise Conflict("This copy is not available", code="export_not_available")
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "tenant_export.downloaded", target=("tenant_export", row.id)
    )
    return row


def tidy_exports(db: Session, tenant_id: UUID) -> None:
    """In the worker: old copies go, and one whose worker died does not block the next."""
    old = select(TenantExport.id).where(
        TenantExport.tenant_id == tenant_id, TenantExport.status == "ready", TenantExport.expires_at <= _now()
    )
    ids = list(db.execute(old).scalars())
    stuck = update(TenantExport).where(
        TenantExport.tenant_id == tenant_id,
        TenantExport.status.in_(("queued", "running")),
        TenantExport.created_at < _now() - STUCK,
    )
    ids += db.execute(
        stuck.values(status="failed", problem="error", finished_at=_now())
        .returning(TenantExport.id)
        .execution_options(synchronize_session=False)
    ).scalars()
    if ids:
        db.execute(
            delete(ExportChunk).where(ExportChunk.tenant_id == tenant_id, ExportChunk.export_id.in_(ids))
        )
        db.execute(
            update(TenantExport)
            .where(TenantExport.id.in_(ids), TenantExport.status == "ready")
            .values(status="removed")
            .execution_options(synchronize_session=False)
        )


# --- Closing --------------------------------------------------------------------------------------------


def get_closure(db: Session, tenant_id: UUID) -> Closure | None:
    return db.get(Closure, tenant_id, populate_existing=True)


def _dates(waiting_days: int) -> dict[str, datetime]:
    closes = _now() + timedelta(days=waiting_days)
    return {"closes_at": closes, "erase_after": closes + timedelta(days=get_settings().erasing_days)}


def request_closing(ctx: TenantContext, body: ClosingIn) -> None:
    """Nothing stops yet. The organisation works on until the day, and can change its mind."""
    if body.name.strip().casefold() != ctx.tenant.name.strip().casefold():
        raise Unprocessable("This is not the name of the organisation", code="name_differs")
    if ctx.tenant.status not in USABLE_STATUSES:
        raise Conflict("This organisation is not active", code="invalid_transition")
    _step_up(ctx, body.password)
    ctx.lock_access()
    row = get_closure(ctx.db, ctx.tenant_id)
    if row and row.status == "requested":
        raise Conflict("Closing was requested already", code="closing_requested")
    dates = _dates(get_settings().closing_days)
    values = {
        "status": "requested", "reason": body.reason, "requested_by": ctx.user_id, "requested_at": _now(),
        **dates,
    }  # fmt: skip
    ctx.db.execute(
        insert(Closure)
        .values(tenant_id=ctx.tenant_id, **values)
        .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
    )
    publish(ctx.db, "closure.requested", ctx.tenant_id)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "closure.requested", target=("tenant", ctx.tenant_id),
        changes={"closes": dates["closes_at"].date().isoformat()}, reason=body.reason,
    )  # fmt: skip


def withdraw_closing(ctx: TenantContext) -> None:
    ctx.lock_access()
    row = get_closure(ctx.db, ctx.tenant_id)
    if row is None or row.status != "requested":
        raise Conflict("Closing was not requested", code="invalid_transition")
    row.status = "withdrawn"
    ctx.db.flush()
    audit.record(ctx.db, ctx.tenant_id, ctx.user_id, "closure.withdrawn", target=("tenant", ctx.tenant_id))


def mark_closed(db: Session, actor: UUID | None, tenant_id: UUID, reason: str) -> None:
    """The platform closes an organisation itself. The same time passes until anything is erased."""
    values = {
        "status": "closed", "reason": reason, "requested_by": actor, "requested_at": _now(), **_dates(0)
    }  # fmt: skip
    db.execute(
        insert(Closure)
        .values(tenant_id=tenant_id, **values)
        .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
    )


def reopen(db: Session, tenant_id: UUID) -> None:
    row = db.get(Closure, tenant_id, with_for_update=True, populate_existing=True)
    if row and row.status == "erased":
        raise Conflict("The records of this organisation were erased", code="erased")
    if row:
        row.status = "withdrawn"
        db.flush()


def set_hold(db: Session, actor: UUID, tenant_id: UUID, reason: str | None) -> None:
    row = db.get(Closure, tenant_id, with_for_update=True, populate_existing=True)
    if row is None or row.status not in ("requested", "closed"):
        raise Conflict("This organisation is not leaving", code="invalid_transition")
    row.hold_reason = reason
    db.flush()
    audit_both(db, actor, tenant_id, "closure.held" if reason else "closure.hold_lifted", {}, reason)


def close_due(db: Session) -> int:
    """In the worker, as the platform. The organisations whose day has come."""
    due = db.execute(
        select(Closure, Tenant)
        .join(Tenant, Tenant.id == Closure.tenant_id)
        .where(Closure.status == "requested", Closure.closes_at <= _now())
        .with_for_update(skip_locked=True)
        .limit(100)
    ).all()
    for closure, tenant in due:
        before, tenant.status, tenant.status_reason = tenant.status, "closed", "Closed at its own request"
        closure.status = "closed"
        db.flush()
        audit_both(db, None, tenant.id, "tenant.closed", {"status": [before, "closed"]}, "Its own request")
    return len(due)
