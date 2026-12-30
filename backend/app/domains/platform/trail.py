"""What the platform does to an organisation is written twice: for us, and where the organisation sees it."""

from uuid import UUID

from sqlalchemy.orm import Session

from app.domains.audit import service as audit


def audit_both(
    db: Session,
    actor: UUID | None,
    tenant_id: UUID,
    action: str,
    changes: dict[str, object],
    reason: str | None = None,
) -> None:
    """Record in the platform trail, and in the tenant's own trail so that the tenant can see it."""
    target = ("tenant", tenant_id)
    audit.record_platform(db, actor, action, target=target, changes=changes, reason=reason)
    audit.record(
        db, tenant_id, actor, action, target=target, changes=changes, reason=reason, actor_type="platform"
    )
