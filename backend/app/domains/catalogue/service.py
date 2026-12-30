from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, Conflict, NotFound, Unprocessable
from app.domains.audit import service as audit
from app.domains.catalogue.models import (
    AttributeDefinition,
    Barcode,
    Brand,
    Category,
    ExchangeRate,
    Product,
    Unit,
    UnitConversion,
    Variant,
)
from app.domains.catalogue.schemas import (
    AttributeIn,
    AttributeOut,
    AttributesPut,
    CategoryIn,
    CategoryOut,
    CategoryPatch,
    PackIn,
    ProductIn,
    ProductPatch,
    RateIn,
    VariantIn,
    VariantOut,
    VariantPut,
)
from app.domains.tenancy.service import apply_changes
from app.security.authz import TenantContext

STALE = "Someone else changed this. Reload and try again"

# Attribute lists for the first categories in the specification. A starting point that each tenant edits.
_STARTER: dict[str, list[AttributeIn]] = {
    "Microfibre and cleaning": [
        AttributeIn(code="gsm", label="Weight", data_type="number", unit_label="GSM", required=True),
        AttributeIn(code="length_cm", label="Length", data_type="number", unit_label="cm", required=True),
        AttributeIn(code="width_cm", label="Width", data_type="number", unit_label="cm", required=True),
        AttributeIn(code="material", label="Material", data_type="text"),
        AttributeIn(code="stitching", label="Edge stitching", data_type="text"),
        AttributeIn(code="absorbency", label="Absorbency", data_type="text"),
    ],
    "Cutting discs": [
        AttributeIn(code="diameter_mm", label="Diameter", data_type="number", unit_label="mm", required=True),
        AttributeIn(
            code="thickness_mm", label="Thickness", data_type="number", unit_label="mm", required=True
        ),
        AttributeIn(code="bore_mm", label="Bore", data_type="number", unit_label="mm", required=True),
        AttributeIn(
            code="for_material",
            label="For cutting",
            data_type="choice",
            choices=["Metal", "Stone", "Universal"],
        ),
        AttributeIn(code="certificate_seen", label="Certificate seen", data_type="boolean"),
    ],
    "Packaging tape": [
        AttributeIn(code="width_mm", label="Width", data_type="number", unit_label="mm", required=True),
        AttributeIn(code="length_m", label="Length", data_type="number", unit_label="m", required=True),
        AttributeIn(code="thickness_micron", label="Thickness", data_type="number", unit_label="micron"),
        AttributeIn(code="adhesive", label="Adhesive", data_type="text"),
    ],
    "Work gloves": [
        AttributeIn(code="material", label="Material", data_type="text", required=True),
        AttributeIn(
            code="size", label="Size", data_type="choice", choices=["S", "M", "L", "XL", "XXL"], required=True
        ),
        AttributeIn(code="thickness_mm", label="Thickness", data_type="number", unit_label="mm"),
        AttributeIn(code="length_cm", label="Length", data_type="number", unit_label="cm"),
        AttributeIn(
            code="chemical_evidence_seen", label="Chemical resistance evidence seen", data_type="boolean"
        ),
    ],
}


def _record(
    ctx: TenantContext, action: str, kind: str, id_: UUID, changes: dict[str, Any] | None = None
) -> None:
    audit.record(ctx.db, ctx.tenant_id, ctx.user_id, action, target=(kind, id_), changes=changes)


def _name_free(ctx: TenantContext, model: Any, name: str, existing: UUID | None = None) -> None:
    clash = select(model.id).where(
        model.tenant_id == ctx.tenant_id, func.lower(model.name) == func.lower(name)
    )
    if existing:
        clash = clash.where(model.id != existing)
    if ctx.db.execute(clash).first():
        raise Conflict("This name is already used", code="duplicate_name")


def _get[M](ctx: TenantContext, model: type[M], id_: UUID, what: str, *, lock: bool = False) -> M:
    stmt = select(model).where(model.tenant_id == ctx.tenant_id, model.id == id_)  # type: ignore[attr-defined]
    row = ctx.db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
    if row is None:
        raise NotFound(f"{what} not found")
    return row


# --- Categories -----------------------------------------------------------------------------------------


def list_categories(ctx: TenantContext, ids: Sequence[UUID] | None = None) -> list[CategoryOut]:
    stmt = select(Category).where(Category.tenant_id == ctx.tenant_id).order_by(func.lower(Category.name))
    if ids is not None:
        stmt = stmt.where(Category.id.in_(ids))
    categories = list(ctx.db.execute(stmt).scalars())
    attributes: dict[UUID, list[AttributeOut]] = {c.id: [] for c in categories}
    for a in ctx.db.execute(
        select(AttributeDefinition)
        .where(
            AttributeDefinition.tenant_id == ctx.tenant_id, AttributeDefinition.category_id.in_(attributes)
        )
        .order_by(AttributeDefinition.position)
    ).scalars():
        attributes[a.category_id].append(AttributeOut.model_validate(a))
    return [
        CategoryOut(
            id=c.id, name=c.name, is_active=c.is_active, version=c.version, attributes=attributes[c.id]
        )
        for c in categories
    ]


def create_category(ctx: TenantContext, body: CategoryIn) -> UUID:
    _name_free(ctx, Category, body.name)
    category = Category(id=uuid4(), tenant_id=ctx.tenant_id, name=body.name)
    ctx.db.add(category)
    ctx.db.flush()
    _record(ctx, "category.created", "category", category.id, {"name": body.name})
    return category.id


def update_category(ctx: TenantContext, category_id: UUID, body: CategoryPatch) -> None:
    category = _get(ctx, Category, category_id, "Category", lock=True)
    if category.version != body.version:
        raise Conflict(STALE, code="stale_version")
    if body.name:
        _name_free(ctx, Category, body.name, category_id)
    if diff := apply_changes(category, body.model_dump(exclude_unset=True, exclude={"version"})):
        category.version += 1
        ctx.db.flush()
        _record(ctx, "category.updated", "category", category_id, diff)


def _write_attributes(ctx: TenantContext, category_id: UUID, attributes: Sequence[AttributeIn]) -> None:
    ctx.db.execute(
        delete(AttributeDefinition).where(
            AttributeDefinition.tenant_id == ctx.tenant_id, AttributeDefinition.category_id == category_id
        )
    )
    ctx.db.add_all(
        AttributeDefinition(tenant_id=ctx.tenant_id, category_id=category_id, position=i, **a.model_dump())
        for i, a in enumerate(attributes)
    )
    ctx.db.flush()


def set_attributes(ctx: TenantContext, category_id: UUID, body: AttributesPut) -> None:
    category = _get(ctx, Category, category_id, "Category", lock=True)
    if category.version != body.version:
        raise Conflict(STALE, code="stale_version")
    _write_attributes(ctx, category_id, body.attributes)
    category.version += 1
    _record(
        ctx,
        "category.attributes_changed",
        "category",
        category_id,
        {"attributes": [a.code for a in body.attributes]},
    )


def add_starter_categories(ctx: TenantContext) -> None:
    """Adds whichever starter categories are missing."""
    for name, attributes in _STARTER.items():
        exists = select(Category.id).where(
            Category.tenant_id == ctx.tenant_id, func.lower(Category.name) == name.lower()
        )
        if ctx.db.execute(exists).first():
            continue
        _write_attributes(ctx, create_category(ctx, CategoryIn(name=name)), attributes)


def validate_attributes(
    definitions: Sequence[AttributeDefinition],
    values: dict[str, Any],
    *,
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Check values against the category. Values of attributes that were removed later may stay as they are."""
    known = {d.code: d for d in definitions}
    problems: list[dict[str, str]] = []
    clean: dict[str, Any] = {}
    for code, value in values.items():
        definition = known.get(code)
        if definition is None:
            if previous and previous.get(code) == value:
                clean[code] = value
            else:
                problems.append(
                    {"field": f"attributes.{code}", "message": "Not an attribute of this category"}
                )
            continue
        if value is None or value == "":
            continue
        kind = definition.data_type
        ok = {
            "text": isinstance(value, str) and len(value) <= 200,
            "number": isinstance(value, int | float) and not isinstance(value, bool) and abs(value) < 1e12,
            "boolean": isinstance(value, bool),
            "choice": value in definition.choices,
        }[kind]
        if ok:
            clean[code] = value
        else:
            problems.append({"field": f"attributes.{code}", "message": f"Expected a {kind}"})
    for d in definitions:
        if d.required and d.code not in clean:
            problems.append({"field": f"attributes.{d.code}", "message": f"{d.label} is required"})
    if problems:
        raise Unprocessable("Check the attributes", code="validation_failed", extra={"errors": problems})
    return clean


# --- Brands and products --------------------------------------------------------------------------------


def create_brand(ctx: TenantContext, name: str) -> Brand:
    _name_free(ctx, Brand, name)
    brand = Brand(id=uuid4(), tenant_id=ctx.tenant_id, name=name)
    ctx.db.add(brand)
    ctx.db.flush()
    _record(ctx, "brand.created", "brand", brand.id, {"name": name})
    return brand


def create_product(ctx: TenantContext, body: ProductIn) -> UUID:
    category = _get(ctx, Category, body.category_id, "Category")
    if not category.is_active:
        raise Conflict("This category is archived", code="category_archived")
    _name_free(ctx, Product, body.name)
    product = Product(id=uuid4(), tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(product)
    ctx.db.flush()
    _record(ctx, "product.created", "product", product.id, {"name": body.name})
    return product.id


def update_product(ctx: TenantContext, product_id: UUID, body: ProductPatch) -> None:
    product = _get(ctx, Product, product_id, "Product", lock=True)
    if product.version != body.version:
        raise Conflict(STALE, code="stale_version")
    if body.name:
        _name_free(ctx, Product, body.name, product_id)
    if diff := apply_changes(product, body.model_dump(exclude_unset=True, exclude={"version"})):
        product.version += 1
        ctx.db.flush()
        _record(ctx, "product.updated", "product", product_id, diff)


# --- Variants -------------------------------------------------------------------------------------------


def _check_variant(
    ctx: TenantContext, product: Product, body: VariantIn, existing: Variant | None
) -> dict[str, Any]:
    units = set(ctx.db.execute(select(Unit.code)).scalars())
    if {body.base_unit_code, *(p.unit_code for p in body.packs)} - units:
        raise Unprocessable("Unknown unit", code="unknown_unit")
    if body.brand_id:
        _get(ctx, Brand, body.brand_id, "Brand")
    own = existing.id if existing else None
    sku = select(Variant.id).where(
        Variant.tenant_id == ctx.tenant_id, Variant.sku == body.sku, Variant.id.is_distinct_from(own)
    )
    if ctx.db.execute(sku).first():
        raise Conflict("This SKU is already used", code="duplicate_sku")
    taken = select(Barcode.code).where(
        Barcode.tenant_id == ctx.tenant_id,
        Barcode.code.in_(body.barcodes),
        Barcode.variant_id.is_distinct_from(own),
    )
    if clash := ctx.db.execute(taken).scalars().first():
        raise Conflict(f"Barcode {clash} belongs to another product", code="duplicate_barcode")
    definitions = ctx.db.execute(
        select(AttributeDefinition).where(
            AttributeDefinition.tenant_id == ctx.tenant_id,
            AttributeDefinition.category_id == product.category_id,
        )
    ).scalars()
    return validate_attributes(
        list(definitions), body.attributes, previous=existing.attributes if existing else None
    )


def _write_children(ctx: TenantContext, variant_id: UUID, body: VariantIn) -> None:
    for model in (Barcode, UnitConversion):
        ctx.db.execute(delete(model).where(model.tenant_id == ctx.tenant_id, model.variant_id == variant_id))
    ctx.db.add_all(Barcode(tenant_id=ctx.tenant_id, code=c, variant_id=variant_id) for c in body.barcodes)
    ctx.db.add_all(
        UnitConversion(tenant_id=ctx.tenant_id, variant_id=variant_id, unit_code=p.unit_code, factor=p.factor)
        for p in body.packs
    )
    ctx.db.flush()


def create_variant(ctx: TenantContext, product_id: UUID, body: VariantIn) -> UUID:
    product = _get(ctx, Product, product_id, "Product")
    attributes = _check_variant(ctx, product, body, None)
    variant = Variant(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        product_id=product_id,
        name=body.name,
        sku=body.sku,
        brand_id=body.brand_id,
        base_unit_code=body.base_unit_code,
        hs_code=body.hs_code,
        attributes=attributes,
    )
    ctx.db.add(variant)
    ctx.db.flush()
    _write_children(ctx, variant.id, body)
    _record(ctx, "variant.created", "variant", variant.id, {"sku": body.sku})
    return variant.id


def update_variant(ctx: TenantContext, variant_id: UUID, body: VariantPut) -> None:
    variant = _get(ctx, Variant, variant_id, "Variant", lock=True)
    if variant.version != body.version:
        raise Conflict(STALE, code="stale_version")
    if variant.base_unit_code != body.base_unit_code:
        # Recorded prices and, later, stock are expressed in this unit.
        raise Conflict("The base unit cannot be changed. Create a new variant", code="base_unit_fixed")
    attributes = _check_variant(ctx, _get(ctx, Product, variant.product_id, "Product"), body, variant)
    diff = apply_changes(
        variant,
        {
            "name": body.name,
            "sku": body.sku,
            "brand_id": body.brand_id,
            "hs_code": body.hs_code,
            "attributes": attributes,
            "is_active": body.is_active,
        },
    )
    _write_children(ctx, variant_id, body)
    variant.version += 1
    ctx.db.flush()
    _record(ctx, "variant.updated", "variant", variant_id, {"fields": sorted(diff)})


def load_variants(ctx: TenantContext, ids: Sequence[UUID]) -> list[VariantOut]:
    """In the order of `ids`."""
    t = ctx.tenant_id
    barcodes: dict[UUID, list[str]] = {i: [] for i in ids}
    for b in ctx.db.execute(
        select(Barcode).where(Barcode.tenant_id == t, Barcode.variant_id.in_(ids)).order_by(Barcode.code)
    ).scalars():
        barcodes[b.variant_id].append(b.code)
    packs: dict[UUID, list[PackIn]] = {i: [] for i in ids}
    for c in ctx.db.execute(
        select(UnitConversion)
        .where(UnitConversion.tenant_id == t, UnitConversion.variant_id.in_(ids))
        .order_by(UnitConversion.factor)
    ).scalars():
        packs[c.variant_id].append(PackIn(unit_code=c.unit_code, factor=c.factor))
    rows = ctx.db.execute(
        select(Variant, Product.name, Product.category_id, Brand.name)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .outerjoin(Brand, (Brand.tenant_id == Variant.tenant_id) & (Brand.id == Variant.brand_id))
        .where(Variant.tenant_id == t, Variant.id.in_(ids))
    )
    found = {
        v.id: VariantOut(
            id=v.id,
            product_id=v.product_id,
            product_name=product_name,
            category_id=category_id,
            name=v.name,
            sku=v.sku,
            hs_code=v.hs_code,
            brand_id=v.brand_id,
            brand_name=brand_name,
            base_unit_code=v.base_unit_code,
            attributes=v.attributes,
            barcodes=barcodes[v.id],
            packs=packs[v.id],
            is_active=v.is_active,
            version=v.version,
        )
        for v, product_name, category_id, brand_name in rows
    }
    return [found[i] for i in ids if i in found]


# --- Units and rates ------------------------------------------------------------------------------------


class PackSizeRequired(AppError):
    status, code, title = 422, "pack_size_required", "Pack size required"


def units_in(db: Session, tenant_id: UUID, variant: Variant, unit_code: str) -> Decimal | None:
    """How many of the variant's base units one `unit_code` holds, or None when the catalogue does not say."""
    if unit_code == variant.base_unit_code:
        return Decimal(1)
    pack = db.get(UnitConversion, (tenant_id, variant.id, unit_code))
    if pack is not None:
        return pack.factor
    units = {u.code: u for u in db.execute(select(Unit)).scalars()}
    given, base = units.get(unit_code), units[variant.base_unit_code]
    if given and given.factor and base.factor and given.dimension == base.dimension:
        return given.factor / base.factor
    return None


def add_rate(ctx: TenantContext, body: RateIn) -> ExchangeRate:
    base = ctx.tenant.base_currency
    if body.currency == base:
        raise Unprocessable("This is already the base currency", code="same_currency")
    exists = select(ExchangeRate.id).where(
        ExchangeRate.tenant_id == ctx.tenant_id,
        ExchangeRate.currency == body.currency,
        ExchangeRate.base_currency == base,
        ExchangeRate.effective_on == body.effective_on,
    )
    if ctx.db.execute(exists).first():
        raise Conflict("There is already a rate for this date", code="duplicate_rate")
    rate = ExchangeRate(id=uuid4(), tenant_id=ctx.tenant_id, base_currency=base, **body.model_dump())
    ctx.db.add(rate)
    ctx.db.flush()
    _record(
        ctx,
        "exchange_rate.added",
        "exchange_rate",
        rate.id,
        {"currency": body.currency, "rate": str(body.rate), "effective_on": str(body.effective_on)},
    )
    return rate


def rate_on(db: Session, tenant_id: UUID, currency: str, base: str, day: date) -> Decimal | None:
    """The latest rate that was in force on that day."""
    if currency == base:
        return Decimal(1)
    return db.execute(
        select(ExchangeRate.rate)
        .where(
            ExchangeRate.tenant_id == tenant_id,
            ExchangeRate.currency == currency,
            ExchangeRate.base_currency == base,
            ExchangeRate.effective_on <= day,
        )
        .order_by(ExchangeRate.effective_on.desc())
        .limit(1)
    ).scalar_one_or_none()
