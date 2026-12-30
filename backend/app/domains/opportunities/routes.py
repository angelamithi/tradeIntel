from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import defer

from app.api.deps import require
from app.core import idempotency
from app.core.errors import NotFound
from app.core.idempotency import IdempotencyKey
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.identity.models import User
from app.domains.opportunities import service
from app.domains.opportunities.models import OpportunitySnapshot as Snapshot
from app.domains.opportunities.schemas import (
    Ranking,
    RatingIn,
    SetupIn,
    SetupOut,
    SnapshotIn,
    SnapshotOut,
    SnapshotRow,
)
from app.security import slow
from app.security.authz import TenantContext

router = APIRouter(prefix="/opportunities", tags=["opportunities"])
Read = Annotated[TenantContext, require("opportunity:read_all")]
Manage = Annotated[TenantContext, require("opportunity:manage")]
Days = Annotated[int, Query(ge=1, le=365)]


@router.get("")
def rank_opportunities(
    ctx: Read, days: Days = 180, category_id: UUID | None = None, branch_id: UUID | None = None
) -> Ranking:
    """Products with approved surveys, best first. Survey answers are estimates, not orders.

    With very many surveys the figures can be up to a minute old. `calculated_at` says when they were worked out.
    """
    name = f"opportunities:{service.get_setup(ctx).version}:{days}:{category_id}:{branch_id}"
    return slow.keep(
        ctx, name, Ranking, lambda: service.rank(ctx, days=days, category_id=category_id, branch_id=branch_id)
    )


@router.get("/export", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def export_opportunities(
    ctx: Annotated[TenantContext, require("opportunity:export")],
    days: Days = 180,
    category_id: UUID | None = None,
    branch_id: UUID | None = None,
) -> Response:
    ctx.check("opportunity:read_all")
    ranking = service.rank(ctx, days=days, category_id=category_id, branch_id=branch_id)
    return Response(
        service.export_csv(ctx, ranking),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="opportunities.csv"'},
    )


@router.get("/setup")
def get_setup(ctx: Read) -> SetupOut:
    return service.get_setup(ctx)


@router.put("/setup")
def save_setup(body: SetupIn, ctx: Manage) -> SetupOut:
    """Saves a new version. Earlier versions stay, because snapshots refer to them."""
    return service.save_setup(ctx, body)


@router.put("/ratings/{variant_id}")
def rate_product(variant_id: UUID, body: RatingIn, ctx: Manage) -> RatingIn:
    service.rate_product(ctx, variant_id, body)
    return body


def _snapshots(ctx: TenantContext) -> Any:
    """Without the payload, which can be large."""
    count = func.jsonb_array_length(Snapshot.payload["ranking"]["items"])
    return (
        select(Snapshot, count, User.full_name)
        .options(defer(Snapshot.payload))
        .outerjoin(User, User.id == Snapshot.created_by)
        .where(Snapshot.tenant_id == ctx.tenant_id)
    )


def _row(row: Any) -> SnapshotRow:
    s, products, author = row
    return SnapshotRow(
        id=s.id, name=s.name, formula_version=s.formula_version, setup_version=s.setup_version,
        products=products, created_by_name=author, created_at=s.created_at,
    )  # fmt: skip


@router.get("/snapshots")
def list_snapshots(ctx: Read, page: Annotated[PageParams, Depends(page_params)]) -> Page[SnapshotRow]:
    return paginate(ctx.db, _snapshots(ctx), Snapshot, page, _row)


def _snapshot(ctx: TenantContext, snapshot_id: UUID) -> SnapshotOut:
    row = ctx.db.execute(_snapshots(ctx).where(Snapshot.id == snapshot_id)).one_or_none()
    if row is None:
        raise NotFound("Snapshot not found")
    payload = ctx.db.execute(
        select(Snapshot.payload).where(Snapshot.tenant_id == ctx.tenant_id, Snapshot.id == snapshot_id)
    ).scalar_one()
    return SnapshotOut(**_row(row).model_dump(), setup=payload["setup"], ranking=payload["ranking"])


@router.post("/snapshots", status_code=201)
def take_snapshot(
    body: SnapshotIn, response: Response, ctx: Manage, key: IdempotencyKey = None
) -> SnapshotOut:
    ctx.check("opportunity:read_all")
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        operation="POST /opportunities/snapshots", body=body, model=SnapshotOut,
        action=lambda: _snapshot(ctx, service.take_snapshot(ctx, body)),
    )  # fmt: skip


@router.get("/snapshots/{snapshot_id}")
def get_snapshot(snapshot_id: UUID, ctx: Read) -> SnapshotOut:
    return _snapshot(ctx, snapshot_id)
