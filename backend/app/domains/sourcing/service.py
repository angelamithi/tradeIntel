"""Suppliers and their offers. Costs here are estimates for comparison; real landed cost needs a shipment."""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select

from app.core.errors import Conflict, NotFound, Unprocessable
from app.domains.audit import service as audit
from app.domains.catalogue import service as catalogue
from app.domains.catalogue.models import AttributeDefinition, Product, Unit, Variant
from app.domains.sourcing.models import Supplier, SupplierContact, SupplierQuote
from app.domains.sourcing.schemas import (
    ComparedQuote,
    QuoteComparison,
    QuoteIn,
    QuoteOut,
    SupplierContactIn,
    SupplierIn,
    SupplierPatch,
)
from app.domains.tenancy.service import apply_changes
from app.security.authz import TenantContext

_SIX, _CENT, _TENTH = Decimal("0.000001"), Decimal("0.01"), Decimal("0.1")
COMPARE_LIMIT = 50


def today(ctx: TenantContext) -> date:
    return datetime.now(ZoneInfo(ctx.tenant.timezone)).date()


def get_supplier(ctx: TenantContext, supplier_id: UUID, *, lock: bool = False) -> Supplier:
    stmt = select(Supplier).where(Supplier.tenant_id == ctx.tenant_id, Supplier.id == supplier_id)
    row = ctx.db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
    if row is None:
        raise NotFound("Supplier not found", code="supplier_not_found")
    return row


def _name_free(ctx: TenantContext, name: str, existing: UUID | None = None) -> None:
    stmt = select(Supplier.id).where(
        Supplier.tenant_id == ctx.tenant_id, func.lower(Supplier.name) == func.lower(name)
    )
    if existing:
        stmt = stmt.where(Supplier.id != existing)
    if ctx.db.execute(stmt).first():
        raise Conflict("This name is already used", code="duplicate_name")


def create_supplier(ctx: TenantContext, body: SupplierIn) -> UUID:
    _name_free(ctx, body.name)
    row = Supplier(id=uuid4(), tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(row)
    ctx.db.flush()
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "supplier.created", target=("supplier", row.id),
        changes={"name": body.name, "country_code": body.country_code},
    )  # fmt: skip
    return row.id


def update_supplier(ctx: TenantContext, supplier_id: UUID, body: SupplierPatch) -> None:
    row = get_supplier(ctx, supplier_id, lock=True)
    if row.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    if body.name:
        _name_free(ctx, body.name, supplier_id)
    diff = apply_changes(row, body.model_dump(exclude_unset=True, exclude={"version"}))
    row.version += 1
    ctx.db.flush()
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "supplier.updated", target=("supplier", supplier_id), changes=diff
    )


def list_contacts(ctx: TenantContext, supplier_id: UUID) -> list[SupplierContact]:
    get_supplier(ctx, supplier_id)
    return list(
        ctx.db.execute(
            select(SupplierContact)
            .where(SupplierContact.tenant_id == ctx.tenant_id, SupplierContact.supplier_id == supplier_id)
            .order_by(SupplierContact.created_at, SupplierContact.id)
        ).scalars()
    )


def set_contacts(ctx: TenantContext, supplier_id: UUID, contacts: Sequence[SupplierContactIn]) -> None:
    get_supplier(ctx, supplier_id, lock=True)
    ctx.db.execute(
        delete(SupplierContact).where(
            SupplierContact.tenant_id == ctx.tenant_id, SupplierContact.supplier_id == supplier_id
        )
    )
    ctx.db.add_all(
        SupplierContact(tenant_id=ctx.tenant_id, supplier_id=supplier_id, **c.model_dump()) for c in contacts
    )
    ctx.db.flush()
    # Only how many: the trail is kept longer than the people.
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "supplier.contacts_changed", target=("supplier", supplier_id),
        changes={"contacts": len(contacts)},
    )  # fmt: skip


# --- Quotes ---------------------------------------------------------------------------------------------


def _variant(ctx: TenantContext, variant_id: UUID) -> Variant:
    row = ctx.db.execute(
        select(Variant).where(Variant.tenant_id == ctx.tenant_id, Variant.id == variant_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Product not found", code="unknown_product")
    return row


def add_quote(ctx: TenantContext, body: QuoteIn) -> UUID:
    supplier = get_supplier(ctx, body.supplier_id)
    if not supplier.is_active:
        raise Conflict("This supplier is archived", code="supplier_archived")
    variant = _variant(ctx, body.variant_id)
    if body.quoted_on > today(ctx):
        raise Unprocessable("The offer cannot be dated in the future", code="future_date")
    if not ctx.db.execute(select(Unit.code).where(Unit.code == body.unit_code)).first():
        raise Unprocessable("Unknown unit", code="unknown_unit")
    known = catalogue.units_in(ctx.db, ctx.tenant_id, variant, body.unit_code)
    size = Decimal(1) if body.unit_code == variant.base_unit_code else body.units_per_pack or known
    if size is None:
        raise catalogue.PackSizeRequired(f"How many {variant.base_unit_code} does one {body.unit_code} hold?")
    row = SupplierQuote(
        id=uuid4(), tenant_id=ctx.tenant_id, created_by=ctx.user_id, units_per_pack=size,
        base_currency=ctx.tenant.base_currency, **body.model_dump(exclude={"units_per_pack"}),
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    # No price: whoever reads the audit trail may not be allowed to see costs.
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "supplier_quote.created", target=("supplier_quote", row.id),
        changes={"supplier_id": str(supplier.id), "variant_id": str(variant.id)},
    )  # fmt: skip
    return row.id


def withdraw_quote(ctx: TenantContext, quote_id: UUID, reason: str) -> None:
    row = ctx.db.execute(
        select(SupplierQuote)
        .where(SupplierQuote.tenant_id == ctx.tenant_id, SupplierQuote.id == quote_id)
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Quote not found", code="quote_not_found")
    if row.withdrawn_at:
        raise Conflict("This quote is already withdrawn", code="invalid_transition")
    row.withdrawn_at = datetime.now(UTC)
    ctx.db.flush()
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "supplier_quote.withdrawn", target=("supplier_quote", quote_id),
        reason=reason,
    )  # fmt: skip


def quote_rows() -> Any:
    return (
        select(SupplierQuote, Supplier, Variant, Product.name)
        .join(
            Supplier,
            (Supplier.tenant_id == SupplierQuote.tenant_id) & (Supplier.id == SupplierQuote.supplier_id),
        )
        .join(
            Variant, (Variant.tenant_id == SupplierQuote.tenant_id) & (Variant.id == SupplierQuote.variant_id)
        )
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
    )


def cost_quotes(ctx: TenantContext, rows: Sequence[Any]) -> list[QuoteOut]:
    """Work out the cost of each offer. An unknown part makes the total unknown, never lower."""
    day, base = today(ctx), ctx.tenant.base_currency
    rates = {
        c: catalogue.rate_on(ctx.db, ctx.tenant_id, c, base, day) for c in {row[0].currency for row in rows}
    }
    out = []
    for q, supplier, variant, product in rows:
        missing = []
        rate = rates[q.currency]
        price = None
        if rate is None:
            missing.append("exchange_rate")
        else:
            price = (q.unit_price * rate / q.units_per_pack).quantize(_SIX, ROUND_HALF_UP)
        # An amount entered in an earlier base currency cannot be added to today's.
        extra = q.extra_cost_per_unit if q.base_currency == base else None
        if extra is None:
            missing.append("extra_costs")
        landed = price + extra if price is not None and extra is not None else None
        units = q.minimum_order * q.units_per_pack
        if q.withdrawn_at:
            status = "withdrawn"
        else:
            status = "expired" if q.valid_until and q.valid_until < day else "open"
        out.append(
            QuoteOut(
                id=q.id, supplier_id=supplier.id, supplier_name=supplier.name, supplier_country=supplier.country_code,
                variant_id=variant.id, product=f"{product}, {variant.name}", base_unit_code=variant.base_unit_code,
                quoted_on=q.quoted_on, valid_until=q.valid_until, status=status, currency=q.currency,
                unit_code=q.unit_code, units_per_pack=q.units_per_pack, unit_price=q.unit_price,
                minimum_order=q.minimum_order, incoterm=q.incoterm, named_place=q.named_place,
                lead_time_days=q.lead_time_days, payment_terms=q.payment_terms, extra_cost_note=q.extra_cost_note,
                meets_specification=q.meets_specification, base_currency=base, exchange_rate=rate,
                price_per_unit=price, extra_cost_per_unit=extra, landed_cost_per_unit=landed,
                minimum_order_units=units,
                minimum_order_cost=None if landed is None else (units * landed).quantize(_CENT, ROUND_HALF_UP),
                missing=missing,
            )
        )  # fmt: skip
    return out


def open_quotes(ctx: TenantContext, variant_ids: Sequence[UUID]) -> list[QuoteOut]:
    """Offers that could be accepted today from active suppliers, cheapest first, unknown cost last."""
    rows = ctx.db.execute(
        quote_rows().where(
            SupplierQuote.tenant_id == ctx.tenant_id,
            SupplierQuote.variant_id.in_(variant_ids),
            SupplierQuote.withdrawn_at.is_(None),
            func.coalesce(SupplierQuote.valid_until, today(ctx)) >= today(ctx),
            Supplier.is_active,
        )
    ).all()
    found = cost_quotes(ctx, rows)
    return sorted(
        found, key=lambda q: (q.landed_cost_per_unit is None, q.landed_cost_per_unit or 0, str(q.id))
    )


def _equivalents(ctx: TenantContext, variant: Variant) -> tuple[list[UUID], list[str]]:
    """Other products of the category, counted in the same unit, whose required attributes are all the same."""
    category = (
        select(Product.category_id)
        .where(Product.tenant_id == ctx.tenant_id, Product.id == variant.product_id)
        .scalar_subquery()
    )
    required = ctx.db.execute(
        select(AttributeDefinition.code, AttributeDefinition.label)
        .where(
            AttributeDefinition.tenant_id == ctx.tenant_id,
            AttributeDefinition.category_id == category,
            AttributeDefinition.required,
        )
        .order_by(AttributeDefinition.position)
    ).all()
    wanted = {code: variant.attributes.get(code) for code, _ in required}
    if not wanted or None in wanted.values():
        return [], []
    ids = ctx.db.execute(
        select(Variant.id)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(
            Variant.tenant_id == ctx.tenant_id,
            Product.category_id == category,
            Variant.id != variant.id,
            Variant.is_active,
            Variant.base_unit_code == variant.base_unit_code,
            Variant.attributes.contains(wanted),
        )
        .order_by(Variant.id)
        .limit(COMPARE_LIMIT)
    ).scalars()
    return list(ids), [label for _, label in required]


def compare(ctx: TenantContext, variant_id: UUID) -> QuoteComparison:
    variant = _variant(ctx, variant_id)
    others, matched = _equivalents(ctx, variant)
    quotes = open_quotes(ctx, [variant_id, *others])[:COMPARE_LIMIT]
    # An offer that is known to miss the specification is shown but is not the yardstick.
    cheapest = next(
        (q.landed_cost_per_unit for q in quotes if q.landed_cost_per_unit and q.meets_specification is not False),
        None,
    )  # fmt: skip
    product = ctx.db.execute(
        select(Product.name).where(Product.tenant_id == ctx.tenant_id, Product.id == variant.product_id)
    ).scalar_one()
    return QuoteComparison(
        variant_id=variant_id, product=f"{product}, {variant.name}", base_unit_code=variant.base_unit_code,
        base_currency=ctx.tenant.base_currency, calculated_at=datetime.now(UTC), matched_on=matched,
        quotes=[
            ComparedQuote(
                **q.model_dump(),
                is_equivalent_product=q.variant_id != variant_id,
                difference_percent=((q.landed_cost_per_unit - cheapest) / cheapest * 100).quantize(_TENTH, ROUND_HALF_UP)
                if cheapest and q.landed_cost_per_unit is not None
                else None,
            )
            for q in quotes
        ],
    )  # fmt: skip
