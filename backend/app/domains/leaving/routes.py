from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.ai.models import PlatformSwitch
from app.api.deps import leaving
from app.core.config import get_settings
from app.core.errors import Conflict
from app.domains.leaving import export, service
from app.domains.leaving.models import TenantExport
from app.domains.leaving.schemas import ClosingIn, ExportIn, ExportOut, LeavingOut
from app.domains.platform.schemas import ClosureOut
from app.domains.tenancy.models import USABLE_STATUSES
from app.security.authz import TenantContext

router = APIRouter(prefix="/leaving", tags=["leaving"])
Take = Annotated[TenantContext, leaving("tenant:export")]
Close = Annotated[TenantContext, leaving("tenant:close")]


@router.get("")
def get_leaving(ctx: Take) -> LeavingOut:
    row = service.get_closure(ctx.db, ctx.tenant_id)
    return LeavingOut(
        name=ctx.tenant.name, status=ctx.tenant.status, can_export=True,
        can_close=ctx.grants.has("tenant:close") and ctx.tenant.status in USABLE_STATUSES,
        closure=ClosureOut.model_validate(row) if row else None, closing_days=get_settings().closing_days,
        erasing_days=get_settings().erasing_days,
    )  # fmt: skip


@router.get("/exports")
def list_exports(ctx: Take) -> list[ExportOut]:
    rows = ctx.db.execute(
        select(TenantExport)
        .where(TenantExport.tenant_id == ctx.tenant_id)
        .order_by(TenantExport.created_at.desc())
        .limit(10)
    ).scalars()
    return [ExportOut.model_validate(r) for r in rows]


@router.post("/exports", status_code=202)
def request_export(body: ExportIn, ctx: Take) -> ExportOut:
    """A copy of all records as one ZIP file. Made in the background; the person gets a mail when it is ready."""
    switch = ctx.db.get(PlatformSwitch, "exports")
    if switch and not switch.enabled:
        raise Conflict("Copies are switched off for everyone at the moment", code="exports_off")
    return ExportOut.model_validate(service.request_export(ctx, body))


@router.get(
    "/exports/{export_id}/content",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/zip": {}}}},
)
def download_export(export_id: UUID, ctx: Take) -> StreamingResponse:
    row = service.open_export(ctx, export_id)
    body: Iterator[bytes] = export.pieces(ctx.tenant_id, export_id)
    name = f"{ctx.tenant.slug}-{row.created_at:%Y-%m-%d}.zip"
    headers = {
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store",
        "Content-Length": str(row.byte_size),
    }  # fmt: skip
    return StreamingResponse(body, media_type="application/zip", headers=headers)


@router.post("/close", status_code=204)
def request_closing(body: ClosingIn, ctx: Close) -> None:
    """The organisation works on until the day, and can change its mind."""
    service.request_closing(ctx, body)


@router.post("/withdraw", status_code=204)
def withdraw_closing(ctx: Close) -> None:
    service.withdraw_closing(ctx)
