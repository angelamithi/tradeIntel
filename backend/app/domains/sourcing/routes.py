from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select

from app.api.deps import require
from app.core import idempotency
from app.core.errors import NotFound
from app.core.idempotency import IdempotencyKey
from app.core.pagination import Page, PageParams, fetch_page, page_params, paginate
from app.domains.access.schemas import ReasonIn
from app.domains.sourcing import service
from app.domains.sourcing.models import Supplier, SupplierQuote
from app.domains.sourcing.schemas import (
    QuoteComparison,
    QuoteIn,
    QuoteOut,
    SupplierContactOut,
    SupplierContactsPut,
    SupplierIn,
    SupplierOut,
    SupplierPatch,
)
from app.security.authz import TenantContext

router = APIRouter(tags=["sourcing"])
Read = Annotated[TenantContext, require("supplier:read_cost")]
Manage = Annotated[TenantContext, require("supplier:manage")]
Paging = Annotated[PageParams, Depends(page_params)]


def _suppliers(ctx: TenantContext) -> Any:
    count = (
        select(func.count())
        .where(
            SupplierQuote.tenant_id == Supplier.tenant_id,
            SupplierQuote.supplier_id == Supplier.id,
            SupplierQuote.withdrawn_at.is_(None),
            func.coalesce(SupplierQuote.valid_until, service.today(ctx)) >= service.today(ctx),
        )
        .correlate(Supplier)
        .scalar_subquery()
    )
    return select(Supplier, count).where(Supplier.tenant_id == ctx.tenant_id)


def _out(row: Any) -> SupplierOut:
    s, count = row
    return SupplierOut(
        id=s.id, name=s.name, country_code=s.country_code, notes=s.notes, is_active=s.is_active,
        version=s.version, created_at=s.created_at, open_quotes=count,
    )  # fmt: skip


def _supplier(ctx: TenantContext, supplier_id: UUID) -> SupplierOut:
    row = ctx.db.execute(_suppliers(ctx).where(Supplier.id == supplier_id)).one_or_none()
    if row is None:
        raise NotFound("Supplier not found", code="supplier_not_found")
    return _out(row)


@router.get("/suppliers")
def list_suppliers(
    ctx: Read,
    page: Paging,
    q: Annotated[str | None, Query(max_length=100)] = None,
    active_only: bool = False,
) -> Page[SupplierOut]:
    stmt = _suppliers(ctx)
    if q:
        stmt = stmt.where(Supplier.name.icontains(q, autoescape=True))
    if active_only:
        stmt = stmt.where(Supplier.is_active)
    return paginate(ctx.db, stmt, Supplier, page, _out)


@router.post("/suppliers", status_code=201)
def create_supplier(
    body: SupplierIn, response: Response, ctx: Manage, key: IdempotencyKey = None
) -> SupplierOut:
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation="POST /suppliers",
        body=body, model=SupplierOut, action=lambda: _supplier(ctx, service.create_supplier(ctx, body)),
    )  # fmt: skip


@router.patch("/suppliers/{supplier_id}")
def update_supplier(supplier_id: UUID, body: SupplierPatch, ctx: Manage) -> SupplierOut:
    service.update_supplier(ctx, supplier_id, body)
    return _supplier(ctx, supplier_id)


@router.get("/suppliers/{supplier_id}/contacts")
def list_contacts(supplier_id: UUID, ctx: Manage) -> list[SupplierContactOut]:
    """People. Only for those who work with suppliers, not for everyone who may see offers."""
    return [SupplierContactOut.model_validate(c) for c in service.list_contacts(ctx, supplier_id)]


@router.put("/suppliers/{supplier_id}/contacts")
def set_contacts(supplier_id: UUID, body: SupplierContactsPut, ctx: Manage) -> list[SupplierContactOut]:
    service.set_contacts(ctx, supplier_id, body.contacts)
    return [SupplierContactOut.model_validate(c) for c in service.list_contacts(ctx, supplier_id)]


@router.get("/suppliers/{supplier_id}")
def get_supplier(supplier_id: UUID, ctx: Read) -> SupplierOut:
    return _supplier(ctx, supplier_id)


def _quote(ctx: TenantContext, quote_id: UUID) -> QuoteOut:
    rows = ctx.db.execute(
        service.quote_rows().where(SupplierQuote.tenant_id == ctx.tenant_id, SupplierQuote.id == quote_id)
    ).all()
    return service.cost_quotes(ctx, rows)[0]


@router.get("/supplier-quotes")
def list_quotes(
    ctx: Read, page: Paging, supplier_id: UUID | None = None, variant_id: UUID | None = None
) -> Page[QuoteOut]:
    """All offers, also expired and withdrawn ones. Costs use today's exchange rate."""
    stmt = service.quote_rows().where(SupplierQuote.tenant_id == ctx.tenant_id)
    if supplier_id:
        stmt = stmt.where(SupplierQuote.supplier_id == supplier_id)
    if variant_id:
        stmt = stmt.where(SupplierQuote.variant_id == variant_id)
    rows, cursor = fetch_page(ctx.db, stmt, SupplierQuote, page)
    return Page(items=service.cost_quotes(ctx, rows), next_cursor=cursor)


@router.post("/supplier-quotes", status_code=201)
def add_quote(body: QuoteIn, response: Response, ctx: Manage, key: IdempotencyKey = None) -> QuoteOut:
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation="POST /supplier-quotes",
        body=body, model=QuoteOut, action=lambda: _quote(ctx, service.add_quote(ctx, body)),
    )  # fmt: skip


@router.get("/supplier-quotes/compare")
def compare_quotes(variant_id: UUID, ctx: Read) -> QuoteComparison:
    """Open offers for one product and for products with the same required attributes, by estimated landed cost."""
    return service.compare(ctx, variant_id)


@router.post("/supplier-quotes/{quote_id}/withdraw")
def withdraw_quote(quote_id: UUID, body: ReasonIn, ctx: Manage) -> QuoteOut:
    service.withdraw_quote(ctx, quote_id, body.reason)
    return _quote(ctx, quote_id)
