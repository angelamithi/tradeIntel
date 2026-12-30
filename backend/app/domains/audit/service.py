import csv
import io
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Select, insert, select
from sqlalchemy.orm import Session

from app.core import telemetry
from app.core.context import client_ip, correlation_id
from app.domains.audit.models import AuditEvent, IdentityAuditEvent, PlatformAuditEvent
from app.domains.identity.models import User

Outcome = Literal["success", "denied", "failure"]
EXPORT_ROW_LIMIT = 10_000


def _common(
    actor: UUID | None,
    action: str,
    outcome: Outcome,
    target: tuple[str, UUID | str] | None,
    changes: Mapping[str, Any] | None,
    reason: str | None,
) -> dict[str, Any]:
    if outcome != "success":
        # Alerts look at these. The code is one of ours, never something that was typed.
        telemetry.SECURITY.labels(action, str((changes or {}).get("code", ""))).inc()
    return {
        "actor_user_id": actor,
        "action": action,
        "outcome": outcome,
        "target_type": target[0] if target else None,
        "target_id": str(target[1]) if target else None,
        "changes": dict(changes or {}),
        "reason": reason,
        "correlation_id": correlation_id.get(),
        "ip_address": client_ip.get(),
    }


def record(
    db: Session,
    tenant_id: UUID,
    actor: UUID | None,
    action: str,
    *,
    target: tuple[str, UUID | str] | None = None,
    outcome: Outcome = "success",
    changes: Mapping[str, Any] | None = None,
    reason: str | None = None,
    actor_type: Literal["user", "platform", "system"] = "user",
) -> None:
    """Append to the tenant trail in the caller's transaction. Never pass secrets in `changes`."""
    db.execute(
        insert(AuditEvent).values(
            tenant_id=tenant_id,
            actor_type=actor_type,
            **_common(actor, action, outcome, target, changes, reason),
        )
    )


def record_platform(
    db: Session,
    actor: UUID | None,
    action: str,
    *,
    target: tuple[str, UUID | str] | None = None,
    outcome: Outcome = "success",
    changes: Mapping[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    db.execute(insert(PlatformAuditEvent).values(**_common(actor, action, outcome, target, changes, reason)))


def record_identity(
    db: Session,
    user_id: UUID | None,
    action: str,
    *,
    outcome: Outcome = "success",
    changes: Mapping[str, Any] | None = None,
) -> None:
    db.execute(insert(IdentityAuditEvent).values(**_common(user_id, action, outcome, None, changes, None)))


def query(
    *,
    action: str | None = None,
    outcome: str | None = None,
    actor_user_id: UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> Select[Any]:
    stmt = select(AuditEvent, User.email).outerjoin(User, User.id == AuditEvent.actor_user_id)
    if action:
        stmt = stmt.where(AuditEvent.action.startswith(action, autoescape=True))
    if outcome:
        stmt = stmt.where(AuditEvent.outcome == outcome)
    if actor_user_id:
        stmt = stmt.where(AuditEvent.actor_user_id == actor_user_id)
    if since:
        stmt = stmt.where(AuditEvent.created_at >= since)
    if until:
        stmt = stmt.where(AuditEvent.created_at < until)
    return stmt


def csv_safe(value: object) -> str:
    """Stop spreadsheets from treating exported text as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


EXPORT_COLUMNS = (
    "time_utc",
    "actor",
    "actor_type",
    "action",
    "outcome",
    "target_type",
    "target_id",
    "reason",
    "correlation_id",
)


def export_csv(db: Session, stmt: Select[Any]) -> tuple[str, int]:
    rows = db.execute(
        stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(EXPORT_ROW_LIMIT)
    ).all()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(EXPORT_COLUMNS)
    for event, email in rows:
        values = (
            event.created_at.isoformat(),
            email or event.actor_user_id,
            event.actor_type,
            event.action,
            event.outcome,
            event.target_type,
            event.target_id,
            event.reason,
            event.correlation_id,
        )
        writer.writerow([csv_safe(v) for v in values])
    return out.getvalue(), len(rows)
