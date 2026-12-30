from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select

from app.ai import service
from app.ai.models import AiRequest
from app.ai.schemas import AiRequestOut, AiSettingsIn, AiSettingsOut, AiStatus, AskIn
from app.api.deps import require
from app.core import idempotency
from app.core.idempotency import IdempotencyKey
from app.core.pagination import Page, PageParams, page_params, paginate
from app.security.authz import TenantContext

router = APIRouter(prefix="/ai", tags=["ai"])
Use = Annotated[TenantContext, require("ai:use")]
Manage = Annotated[TenantContext, require("ai:manage")]


def _out(row: AiRequest) -> AiRequestOut:
    return AiRequestOut.model_validate(row, from_attributes=True)


@router.get("/status")
def get_status(ctx: Use) -> AiStatus:
    return service.status(ctx)


@router.get("/settings")
def get_ai_settings(ctx: Manage) -> AiSettingsOut:
    return service.get_ai_settings(ctx)


@router.put("/settings")
def save_ai_settings(body: AiSettingsIn, ctx: Manage) -> AiSettingsOut:
    return service.save_ai_settings(ctx, body)


@router.get("/requests")
def list_requests(ctx: Use, page: Annotated[PageParams, Depends(page_params)]) -> Page[AiRequestOut]:
    """The questions this person asked."""
    service.fail_stuck(ctx)
    stmt = select(AiRequest).where(AiRequest.tenant_id == ctx.tenant_id, AiRequest.user_id == ctx.user_id)
    return paginate(ctx.db, stmt, AiRequest, page, lambda r: _out(r[0]))


@router.post("/requests", status_code=202)
def ask(body: AskIn, response: Response, ctx: Use, key: IdempotencyKey = None) -> AiRequestOut:
    """Queues the question. Ask for the request again until its status is done or failed."""
    return idempotency.run(
        ctx.db,
        response,
        key=key,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        operation="POST /ai/requests",
        body=body,
        model=AiRequestOut,
        action=lambda: _out(service.get_request(ctx, service.ask(ctx, body))),
    )


@router.get("/requests/{request_id}")
def get_request(request_id: UUID, ctx: Use) -> AiRequestOut:
    return _out(service.get_request(ctx, request_id))
