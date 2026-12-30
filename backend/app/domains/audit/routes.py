from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import Select

from app.api.deps import require
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.audit import service
from app.domains.audit.models import AuditEvent
from app.security.authz import TenantContext

router = APIRouter(prefix="/audit-events", tags=["audit"])


class AuditEventOut(BaseModel):
    id: UUID
    created_at: datetime
    actor_type: str
    actor_user_id: UUID | None
    actor_email: str | None
    action: str
    outcome: str
    target_type: str | None
    target_id: str | None
    reason: str | None
    correlation_id: str
    changes: dict[str, Any]


def _filters(
    action: Annotated[str | None, Query(max_length=60, description="Action prefix")] = None,
    outcome: Literal["success", "denied", "failure"] | None = None,
    actor_user_id: UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> Select[Any]:
    return service.query(
        action=action, outcome=outcome, actor_user_id=actor_user_id, since=since, until=until
    )


Filtered = Annotated[Any, Depends(_filters)]


def _out(row: Any) -> AuditEventOut:
    e: AuditEvent = row[0]
    return AuditEventOut(
        id=e.id,
        created_at=e.created_at,
        actor_type=e.actor_type,
        actor_user_id=e.actor_user_id,
        actor_email=row[1],
        action=e.action,
        outcome=e.outcome,
        target_type=e.target_type,
        target_id=e.target_id,
        reason=e.reason,
        correlation_id=e.correlation_id,
        changes=e.changes,
    )


@router.get("")
def list_events(
    ctx: Annotated[TenantContext, require("audit:read_all")],
    page: Annotated[PageParams, Depends(page_params)],
    stmt: Filtered,
) -> Page[AuditEventOut]:
    return paginate(ctx.db, stmt.where(AuditEvent.tenant_id == ctx.tenant_id), AuditEvent, page, _out)


@router.get("/export", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def export_events(ctx: Annotated[TenantContext, require("audit:export")], stmt: Filtered) -> Response:
    """At most 10,000 of the newest matching rows. The X-Row-Limit header states the cap."""
    text, rows = service.export_csv(ctx.db, stmt.where(AuditEvent.tenant_id == ctx.tenant_id))
    service.record(ctx.db, ctx.tenant_id, ctx.user_id, "audit.exported", changes={"rows": rows})
    return Response(
        text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="audit-events.csv"',
            "X-Row-Limit": str(service.EXPORT_ROW_LIMIT),
        },
    )
