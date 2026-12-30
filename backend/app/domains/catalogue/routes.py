from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, or_, select

from app.api.deps import require
from app.core import idempotency
from app.core.errors import NotFound
from app.core.idempotency import IdempotencyKey
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.catalogue import service
from app.domains.catalogue.models import Barcode, Brand, Category, ExchangeRate, Product, Unit, Variant
from app.domains.catalogue.schemas import (
    AttributesPut,
    BrandIn,
    BrandOut,
    CategoryIn,
    CategoryOut,
    CategoryPatch,
    ProductIn,
    ProductOut,
    ProductPatch,
    RateIn,
    RateOut,
    UnitOut,
    VariantIn,
    VariantOut,
    VariantPut,
)
from app.security.authz import TenantContext

router = APIRouter(tags=["catalogue"])
Read = Annotated[TenantContext, require("catalogue:read_all")]
Manage = Annotated[TenantContext, require("catalogue:manage")]
Paging = Annotated[PageParams, Depends(page_params)]
Search = Annotated[str | None, Query(max_length=100)]


@router.get("/units")
def list_units(ctx: Read) -> list[UnitOut]:
    return [
        UnitOut.model_validate(u)
        for u in ctx.db.execute(select(Unit).order_by(Unit.dimension, Unit.factor, Unit.name)).scalars()
    ]


def _category(ctx: TenantContext, category_id: UUID) -> CategoryOut:
    return service.list_categories(ctx, [category_id])[0]


@router.get("/categories")
def list_categories(ctx: Read) -> list[CategoryOut]:
    return service.list_categories(ctx)


@router.post("/categories", status_code=201)
def create_category(
    body: CategoryIn, response: Response, ctx: Manage, key: IdempotencyKey = None
) -> CategoryOut:
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation="POST /categories",
        body=body, model=CategoryOut, action=lambda: _category(ctx, service.create_category(ctx, body)),
    )  # fmt: skip


@router.post("/categories/starter")
def add_starter_categories(ctx: Manage) -> list[CategoryOut]:
    """Add the example categories with their attributes. Existing ones are left alone."""
    service.add_starter_categories(ctx)
    return service.list_categories(ctx)


@router.patch("/categories/{category_id}")
def update_category(category_id: UUID, body: CategoryPatch, ctx: Manage) -> CategoryOut:
    service.update_category(ctx, category_id, body)
    return _category(ctx, category_id)


@router.put("/categories/{category_id}/attributes")
def set_attributes(category_id: UUID, body: AttributesPut, ctx: Manage) -> CategoryOut:
    service.set_attributes(ctx, category_id, body)
    return _category(ctx, category_id)


@router.get("/brands")
def list_brands(ctx: Read) -> list[BrandOut]:
    stmt = select(Brand).where(Brand.tenant_id == ctx.tenant_id).order_by(func.lower(Brand.name)).limit(1000)
    return [BrandOut.model_validate(b) for b in ctx.db.execute(stmt).scalars()]


@router.post("/brands", status_code=201)
def create_brand(body: BrandIn, ctx: Manage) -> BrandOut:
    return BrandOut.model_validate(service.create_brand(ctx, body.name))


_VARIANTS = (
    select(func.count())
    .where(Variant.tenant_id == Product.tenant_id, Variant.product_id == Product.id)
    .correlate(Product)
    .scalar_subquery()
)


def _products(ctx: TenantContext) -> Any:
    return (
        select(Product, Category.name, _VARIANTS)
        .join(Category, (Category.tenant_id == Product.tenant_id) & (Category.id == Product.category_id))
        .where(Product.tenant_id == ctx.tenant_id)
    )


def _product_out(row: Any) -> ProductOut:
    p, category_name, count = row
    return ProductOut(
        id=p.id, category_id=p.category_id, category_name=category_name, name=p.name, description=p.description,
        is_active=p.is_active, version=p.version, variant_count=count, created_at=p.created_at,
    )  # fmt: skip


def _product(ctx: TenantContext, product_id: UUID) -> ProductOut:
    row = ctx.db.execute(_products(ctx).where(Product.id == product_id)).one_or_none()
    if row is None:
        raise NotFound("Product not found")
    return _product_out(row)


@router.get("/products")
def list_products(
    ctx: Read, page: Paging, q: Search = None, category_id: UUID | None = None
) -> Page[ProductOut]:
    stmt = _products(ctx)
    if q:
        stmt = stmt.where(Product.name.icontains(q, autoescape=True))
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    return paginate(ctx.db, stmt, Product, page, _product_out)


@router.post("/products", status_code=201)
def create_product(
    body: ProductIn, response: Response, ctx: Manage, key: IdempotencyKey = None
) -> ProductOut:
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation="POST /products",
        body=body, model=ProductOut, action=lambda: _product(ctx, service.create_product(ctx, body)),
    )  # fmt: skip


@router.get("/products/{product_id}")
def get_product(product_id: UUID, ctx: Read) -> ProductOut:
    return _product(ctx, product_id)


@router.patch("/products/{product_id}")
def update_product(product_id: UUID, body: ProductPatch, ctx: Manage) -> ProductOut:
    service.update_product(ctx, product_id, body)
    return _product(ctx, product_id)


@router.get("/variants")
def list_variants(
    ctx: Read,
    q: Search = None,
    product_id: UUID | None = None,
    barcode: Search = None,
    active_only: bool = False,
) -> list[VariantOut]:
    """At most 100. Search by name, product or SKU, or look one up by its exact barcode."""
    stmt = (
        select(Variant.id)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(Variant.tenant_id == ctx.tenant_id)
        .order_by(func.lower(Product.name), func.lower(Variant.name), Variant.id)
        .limit(100)
    )
    if product_id:
        stmt = stmt.where(Variant.product_id == product_id)
    if active_only:
        stmt = stmt.where(Variant.is_active, Product.is_active)
    if q:
        stmt = stmt.where(
            or_(*(c.icontains(q, autoescape=True) for c in (Variant.name, Product.name, Variant.sku)))
        )
    if barcode:
        stmt = stmt.where(
            Variant.id.in_(
                select(Barcode.variant_id).where(Barcode.tenant_id == ctx.tenant_id, Barcode.code == barcode)
            )
        )
    return service.load_variants(ctx, list(ctx.db.execute(stmt).scalars()))


@router.post("/products/{product_id}/variants", status_code=201)
def create_variant(product_id: UUID, body: VariantIn, ctx: Manage) -> VariantOut:
    return service.load_variants(ctx, [service.create_variant(ctx, product_id, body)])[0]


@router.put("/variants/{variant_id}")
def update_variant(variant_id: UUID, body: VariantPut, ctx: Manage) -> VariantOut:
    service.update_variant(ctx, variant_id, body)
    return service.load_variants(ctx, [variant_id])[0]


@router.get("/exchange-rates")
def list_rates(ctx: Read) -> list[RateOut]:
    """The latest 200."""
    stmt = (
        select(ExchangeRate)
        .where(ExchangeRate.tenant_id == ctx.tenant_id)
        .order_by(ExchangeRate.effective_on.desc(), ExchangeRate.currency)
        .limit(200)
    )
    return [RateOut.model_validate(r) for r in ctx.db.execute(stmt).scalars()]


@router.post("/exchange-rates", status_code=201)
def add_rate(body: RateIn, ctx: Manage) -> RateOut:
    return RateOut.model_validate(service.add_rate(ctx, body))
