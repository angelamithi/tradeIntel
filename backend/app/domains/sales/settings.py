"""Seller details, tax rates, price lists and the terms of customers. Nothing about taxes is supplied or
assumed."""

from collections.abc import Collection
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import Conflict, NotFound, Unprocessable
from app.domains.catalogue import service as catalogue
from app.domains.catalogue.models import Unit, Variant
from app.domains.customers import service as customers
from app.domains.sales.common import now, record, same_version
from app.domains.sales.models import (
    CreditNote,
    CustomerTerms,
    Invoice,
    Price,
    PriceList,
    ProductTax,
    SalesSettings,
    SalesTaxRate,
)
from app.domains.sales.schemas import (
    PriceIn,
    PriceListIn,
    PriceListPatch,
    ProductTaxIn,
    SettingsIn,
    TaxRateIn,
    TermsIn,
)
from app.domains.sourcing.service import today
from app.domains.tenancy.service import apply_changes
from app.security.authz import TenantContext

NO_TAX: tuple[str | None, Decimal] = (None, Decimal(0))


def get_settings(ctx: TenantContext) -> SettingsIn:
    row = ctx.db.get(SalesSettings, ctx.tenant_id, populate_existing=True)
    if row is None:
        return SettingsIn.model_construct(
            **{**SettingsIn(legal_name="unset", version=0).model_dump(), "legal_name": ""}
        )
    return SettingsIn.model_validate(row)


def set_settings(ctx: TenantContext, body: SettingsIn) -> None:
    ctx.lock_access()  # Serialises the first insert as well
    before = get_settings(ctx)
    same_version(before, body.version)
    if body.charges_tax and not body.tax_pin:
        raise Unprocessable("Enter the tax number of the seller to charge tax", code="tax_pin_missing")
    if body.default_tax_code and body.default_tax_code not in rates(ctx, today(ctx)):
        raise Unprocessable("There is no rate in force with this code", code="unknown_tax_code")
    for prefix, other in ((body.invoice_prefix, CreditNote.number), (body.credit_prefix, Invoice.number)):
        used = select(other).where(other.startswith(f"{prefix}-", autoescape=True)).limit(1)
        if ctx.db.execute(used).first():
            raise Conflict("This prefix was used for the other kind of document", code="prefix_used")
    row = ctx.db.get(SalesSettings, ctx.tenant_id) or SalesSettings(tenant_id=ctx.tenant_id)
    for name, value in body.model_dump(exclude={"version"}).items():
        setattr(row, name, value)
    row.version = body.version + 1
    ctx.db.add(row)
    ctx.db.flush()
    old, new = (x.model_dump(mode="json", exclude={"version"}) for x in (before, body))
    record(
        ctx, "sales_settings.changed", "tenant", ctx.tenant_id,
        {k: [old[k], new[k]] for k in old if old[k] != new[k]},
    )  # fmt: skip


# --- Tax ------------------------------------------------------------------------------------------------


def add_rate(ctx: TenantContext, body: TaxRateIn) -> SalesTaxRate:
    row = SalesTaxRate(
        id=uuid4(), tenant_id=ctx.tenant_id, created_by=ctx.user_id, created_at=now(), **body.model_dump()
    )
    ctx.db.add(row)
    ctx.db.flush()
    record(ctx, "sales_tax.added", "sales_tax_rate", row.id, body.model_dump(mode="json"))
    return row


def withdraw_rate(ctx: TenantContext, rate_id: UUID, reason: str) -> None:
    """Invoices keep the rate they were issued with."""
    row = ctx.db.execute(
        select(SalesTaxRate)
        .where(SalesTaxRate.tenant_id == ctx.tenant_id, SalesTaxRate.id == rate_id)
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Tax rate not found", code="tax_rate_not_found")
    if row.withdrawn_at:
        raise Conflict("This rate was already withdrawn", code="invalid_transition")
    row.withdrawn_at = now()
    ctx.db.flush()
    record(ctx, "sales_tax.withdrawn", "sales_tax_rate", row.id, {"code": row.code}, reason)


def rates(ctx: TenantContext, day: date) -> dict[str, Decimal]:
    """Code to percent, in force on that day."""
    rows = ctx.db.execute(
        select(SalesTaxRate.code, SalesTaxRate.percent)
        .where(
            SalesTaxRate.tenant_id == ctx.tenant_id,
            SalesTaxRate.withdrawn_at.is_(None),
            SalesTaxRate.effective_from <= day,
        )
        .order_by(SalesTaxRate.code, SalesTaxRate.effective_from, SalesTaxRate.created_at)
    )
    return {code: percent for code, percent in rows}


def product_codes(ctx: TenantContext, variant_ids: Collection[UUID]) -> dict[UUID, str]:
    rows = ctx.db.execute(
        select(ProductTax.variant_id, ProductTax.tax_code).where(
            ProductTax.tenant_id == ctx.tenant_id, ProductTax.variant_id.in_(variant_ids)
        )
    )
    return {v: code for v, code in rows}


def set_product_tax(ctx: TenantContext, body: ProductTaxIn) -> None:
    variant = _variant(ctx, body.variant_id)
    if body.tax_code is None:
        ctx.db.execute(
            delete(ProductTax).where(
                ProductTax.tenant_id == ctx.tenant_id, ProductTax.variant_id == body.variant_id
            )
        )
    else:
        if body.tax_code not in rates(ctx, today(ctx)):
            raise Unprocessable("There is no rate in force with this code", code="unknown_tax_code")
        ctx.db.execute(
            insert(ProductTax)
            .values(tenant_id=ctx.tenant_id, **body.model_dump())
            .on_conflict_do_update(
                index_elements=["tenant_id", "variant_id"], set_={"tax_code": body.tax_code}
            )
        )
    record(ctx, "product_tax.changed", "product", variant.id, {"sku": variant.sku, "tax_code": body.tax_code})


def taxes(
    ctx: TenantContext, variant_ids: Collection[UUID], day: date
) -> dict[UUID, tuple[str | None, Decimal]]:
    """Refuses rather than guesses when a product has no code or a code has no rate."""
    settings = get_settings(ctx)
    if not settings.charges_tax:
        return dict.fromkeys(variant_ids, NO_TAX)
    codes, known = product_codes(ctx, variant_ids), rates(ctx, day)
    out: dict[UUID, tuple[str | None, Decimal]] = {}
    for id_ in variant_ids:
        code = codes.get(id_) or settings.default_tax_code
        if code is None:
            raise Conflict(
                "A product has no tax code", code="tax_code_missing", extra={"variant_id": str(id_)}
            )
        if code not in known:
            raise Conflict(f"No rate is in force for tax code {code}", code="tax_rate_missing")
        out[id_] = (code, known[code])
    return out


# --- Price lists ----------------------------------------------------------------------------------------


def get_list(ctx: TenantContext, list_id: UUID, *, lock: bool = False) -> PriceList:
    stmt = select(PriceList).where(PriceList.tenant_id == ctx.tenant_id, PriceList.id == list_id)
    row = ctx.db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
    if row is None:
        raise NotFound("Price list not found", code="price_list_not_found")
    return row


def _name_free(ctx: TenantContext, name: str, existing: UUID | None = None) -> None:
    found = select(PriceList.id).where(
        PriceList.tenant_id == ctx.tenant_id,
        func.lower(PriceList.name) == name.lower(),
        PriceList.id != existing,
    )
    if existing is None:
        found = select(PriceList.id).where(
            PriceList.tenant_id == ctx.tenant_id, func.lower(PriceList.name) == name.lower()
        )
    if ctx.db.execute(found).first():
        raise Conflict("This name is already used", code="name_taken")


def _one_default(ctx: TenantContext) -> None:
    ctx.db.execute(
        update(PriceList)
        .where(PriceList.tenant_id == ctx.tenant_id, PriceList.is_default)
        .values(is_default=False)
        .execution_options(synchronize_session="fetch")
    )


def create_list(ctx: TenantContext, body: PriceListIn) -> PriceList:
    _name_free(ctx, body.name)
    if body.is_default:
        _one_default(ctx)
    row = PriceList(id=uuid4(), tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(row)
    ctx.db.flush()
    record(ctx, "price_list.created", "price_list", row.id, body.model_dump())
    return row


def update_list(ctx: TenantContext, list_id: UUID, body: PriceListPatch) -> PriceList:
    row = get_list(ctx, list_id, lock=True)
    values = body.model_dump(exclude_unset=True, exclude_none=True)
    if "name" in values:
        _name_free(ctx, values["name"], row.id)
    is_active = values.get("is_active", row.is_active)
    if not is_active and (row.is_default or values.get("is_default")):
        raise Conflict("Choose another standard price list first", code="default_price_list")
    if values.get("is_default") and not row.is_default:
        _one_default(ctx)
    diff = apply_changes(row, values)
    ctx.db.flush()
    if diff:
        record(ctx, "price_list.updated", "price_list", row.id, diff)
    return row


def _variant(ctx: TenantContext, variant_id: UUID) -> Variant:
    row = ctx.db.execute(
        select(Variant).where(Variant.tenant_id == ctx.tenant_id, Variant.id == variant_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Product not found", code="variant_not_found")
    return row


def pack_size(ctx: TenantContext, variant: Variant, unit_code: str, given: Decimal | None) -> Decimal:
    if not ctx.db.execute(select(Unit.code).where(Unit.code == unit_code)).first():
        raise Unprocessable("Unknown unit", code="unknown_unit")
    if unit_code == variant.base_unit_code:
        return Decimal(1)
    size = given or catalogue.units_in(ctx.db, ctx.tenant_id, variant, unit_code)
    if size is None:
        raise catalogue.PackSizeRequired(f"How many {variant.base_unit_code} does one {unit_code} hold?")
    return size


def set_price(ctx: TenantContext, list_id: UUID, body: PriceIn) -> None:
    get_list(ctx, list_id)
    variant = _variant(ctx, body.variant_id)
    size = pack_size(ctx, variant, body.unit_code, body.units_per_pack)
    row = Price(
        id=uuid4(), tenant_id=ctx.tenant_id, price_list_id=list_id, created_by=ctx.user_id,
        **{**body.model_dump(), "units_per_pack": size},
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    record(
        ctx,
        "price.changed",
        "price_list",
        list_id,
        {
            "sku": variant.sku,
            "unit": body.unit_code,
            "price": None if body.price is None else str(body.price),
            "from": body.effective_from.isoformat(),
        },
    )


PriceKey = tuple[UUID, str]


def prices(
    ctx: TenantContext, list_id: UUID, day: date, variant_ids: Collection[UUID] | None = None
) -> dict[PriceKey, Price]:
    """In force on that day. Of two from the same day, the later entry counts."""
    stmt = select(Price).where(
        Price.tenant_id == ctx.tenant_id, Price.price_list_id == list_id, Price.effective_from <= day
    )
    if variant_ids is not None:
        stmt = stmt.where(Price.variant_id.in_(variant_ids))
    stmt = stmt.distinct(Price.variant_id, Price.unit_code).order_by(
        Price.variant_id, Price.unit_code, Price.effective_from.desc(), Price.created_at.desc(), Price.id
    )
    return {(p.variant_id, p.unit_code): p for p in ctx.db.execute(stmt).scalars() if p.price is not None}


# --- Terms of a customer --------------------------------------------------------------------------------


def get_terms(ctx: TenantContext, customer_id: UUID) -> TermsIn:
    row = ctx.db.get(CustomerTerms, (ctx.tenant_id, customer_id), populate_existing=True)
    return TermsIn.model_validate(row) if row else TermsIn(version=0)


def set_terms(ctx: TenantContext, customer_id: UUID, body: TermsIn) -> None:
    customers.get_customer(ctx, customer_id, lock=True)
    before = get_terms(ctx, customer_id)
    same_version(before, body.version)
    if body.price_list_id and not get_list(ctx, body.price_list_id).is_active:
        raise Conflict("This price list is no longer used", code="price_list_inactive")
    row = ctx.db.get(CustomerTerms, (ctx.tenant_id, customer_id)) or CustomerTerms(
        tenant_id=ctx.tenant_id, customer_id=customer_id
    )
    for name, value in body.model_dump(exclude={"version"}).items():
        setattr(row, name, value)
    row.version = body.version + 1
    ctx.db.add(row)
    ctx.db.flush()
    old, new = (x.model_dump(mode="json", exclude={"version"}) for x in (before, body))
    record(
        ctx, "customer_terms.changed", "customer", customer_id,
        {k: [old[k], new[k]] for k in old if old[k] != new[k]},
    )  # fmt: skip


def list_for(ctx: TenantContext, customer_id: UUID) -> PriceList | None:
    chosen = get_terms(ctx, customer_id).price_list_id
    if chosen and (row := get_list(ctx, chosen)).is_active:
        return row
    return ctx.db.execute(
        select(PriceList).where(PriceList.tenant_id == ctx.tenant_id, PriceList.is_default)
    ).scalar_one_or_none()
