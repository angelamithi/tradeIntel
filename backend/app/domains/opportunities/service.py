"""Collects the evidence for each product and applies the formula in scoring.py."""

import csv
import io
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import case, func, null, select
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import Conflict, NotFound
from app.domains.audit import service as audit
from app.domains.catalogue.models import Category, Product, Variant
from app.domains.opportunities import scoring
from app.domains.opportunities.models import OpportunitySnapshot, ProductRating, ScoringSetup
from app.domains.opportunities.schemas import (
    ComponentOut,
    OpportunityOut,
    Ranking,
    RatingIn,
    ScenarioIn,
    ScenarioOut,
    Scenarios,
    SetupIn,
    SetupOut,
    SnapshotIn,
    Weights,
)
from app.domains.opportunities.scoring import Evidence, Scenario
from app.domains.research.models import Observation, Survey
from app.domains.sourcing import service as sourcing
from app.domains.sourcing.schemas import QuoteOut
from app.security.authz import TenantContext

LIST_LIMIT = 200
_D = Decimal

# Starting assumptions, shown as such until the organisation saves its own.
DEFAULT_SETUP = SetupOut(
    version=0,
    weights=Weights(**scoring.DEFAULT_WEIGHTS),
    scenarios=Scenarios(
        conservative=ScenarioIn(share_percent=_D(5), price_change_percent=_D(-10), cost_change_percent=_D(10)),
        base=ScenarioIn(share_percent=_D(10), price_change_percent=_D(0), cost_change_percent=_D(0)),
        optimistic=ScenarioIn(share_percent=_D(20), price_change_percent=_D(5), cost_change_percent=_D(-5)),
    ),
    sales_tax_percent=None,
    stock_days=45,
    capital_available=None,
    monthly_profit_target=None,
    monthly_fixed_costs=None,
    formula_version=scoring.FORMULA_VERSION,
    changed_at=None,
)  # fmt: skip


def get_setup(ctx: TenantContext) -> SetupOut:
    row = ctx.db.execute(
        select(ScoringSetup)
        .where(ScoringSetup.tenant_id == ctx.tenant_id)
        .order_by(ScoringSetup.version.desc())
        .limit(1)
    ).scalar_one_or_none()
    if row is None:
        return DEFAULT_SETUP
    values = {f: getattr(row, f) for f in SetupIn.model_fields}
    return SetupOut(**values, formula_version=scoring.FORMULA_VERSION, changed_at=row.created_at)


def save_setup(ctx: TenantContext, body: SetupIn) -> SetupOut:
    before = get_setup(ctx)
    if before.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    values = body.model_dump(mode="json", include={"weights", "scenarios"})
    # Two people saving at once collide on the primary key, which answers 409.
    ctx.db.add(
        ScoringSetup(
            tenant_id=ctx.tenant_id, created_by=ctx.user_id, **values, version=body.version + 1,
            **body.model_dump(exclude={"version", "weights", "scenarios"}),
        )
    )  # fmt: skip
    ctx.db.flush()
    old, new = before.model_dump(mode="json"), body.model_dump(mode="json")
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "opportunity.setup_changed", target=("tenant", ctx.tenant_id),
        changes={"version": body.version + 1, "fields": [k for k in new if k != "version" and old[k] != new[k]]},
    )  # fmt: skip
    return get_setup(ctx)


def rate_product(ctx: TenantContext, variant_id: UUID, body: RatingIn) -> None:
    found = select(Variant.id).where(Variant.tenant_id == ctx.tenant_id, Variant.id == variant_id)
    if not ctx.db.execute(found).first():
        raise NotFound("Product not found", code="unknown_product")
    values = {**body.model_dump(), "updated_by": ctx.user_id}
    ctx.db.execute(
        insert(ProductRating)
        .values(tenant_id=ctx.tenant_id, variant_id=variant_id, **values)
        .on_conflict_do_update(
            index_elements=["tenant_id", "variant_id"], set_={**values, "updated_at": func.now()}
        )
    )
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "opportunity.rated", target=("variant", variant_id),
        changes=body.model_dump(include={"competition", "handling"}),
    )  # fmt: skip


# --- Evidence -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Product:
    label: str
    category: str
    base_unit: str
    evidence: Evidence
    price_level: str | None
    prices_left_out: int
    quotes: list[QuoteOut]
    quote: QuoteOut | None
    rating: RatingIn | None


def _collect(
    ctx: TenantContext,
    setup: SetupOut,
    days: int,
    category_id: UUID | None,
    branch_id: UUID | None,
    now: datetime,
) -> dict[UUID, _Product]:
    """Figures over all approved surveys of the organisation.

    The permission opportunity:read_all covers these totals, so survey visibility does not narrow them. No single
    survey, business or person appears in the result.
    """
    o, t = Observation, ctx.tenant_id
    price, tax = o.normal_buying_price, setup.sales_tax_percent
    included = price * 100 / (100 + tax) if tax is not None else null()
    net = case((o.tax_basis == "excluded", price), (o.tax_basis == "included", included), else_=null())
    # Base currency changed since: an old figure in another currency is not comparable.
    net = case((o.base_currency == ctx.tenant.base_currency, net), else_=null())
    # Materialised once and read three times.
    rows = (
        select(
            o.variant_id, Survey.customer_id, Survey.visited_at, o.created_at, o.id, o.price_level, net.label("net"),
            price.label("price"), (o.monthly_demand * o.units_per_pack).label("demand"), o.willingness,
            case(scoring.FREQUENCY_POINTS, value=o.purchase_frequency).label("frequency"), o.commitment,
        )
        .join(Survey, (Survey.tenant_id == o.tenant_id) & (Survey.id == o.survey_id))
        .join(Variant, (Variant.tenant_id == o.tenant_id) & (Variant.id == o.variant_id))
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(
            o.tenant_id == t, o.superseded_at.is_(None), Survey.status == "approved", Variant.is_active,
            Survey.visited_at >= now - timedelta(days=days),
        )
    )  # fmt: skip
    if category_id:
        rows = rows.where(Product.category_id == category_id)
    if branch_id:
        rows = rows.where(Survey.branch_id == branch_id)
    base = rows.cte("evidence").prefix_with("MATERIALIZED", dialect="postgresql")
    newest = (base.c.visited_at.desc(), base.c.created_at.desc(), base.c.id)

    # What each business said last counts once, however often it was visited.
    last = (
        select(base)
        .distinct(base.c.variant_id, base.c.customer_id)
        .order_by(base.c.variant_id, base.c.customer_id, *newest)
        .subquery()
    )
    answers = (
        select(
            last.c.variant_id, func.count().label("businesses"), func.sum(last.c.demand).label("demand"),
            func.count(last.c.demand).label("demand_businesses"), func.avg(last.c.willingness).label("willingness"),
            func.avg(last.c.frequency).label("frequency"),
            *(func.count(case((last.c.commitment == c, 1))).label(c) for c in ("verbal", "written", "deposit")),
        )
        .group_by(last.c.variant_id)
        .subquery()
    )  # fmt: skip
    totals = (
        select(
            base.c.variant_id, func.count().label("observations"), func.max(base.c.visited_at).label("latest"),
            func.count(case((base.c.price.is_not(None) & base.c.net.is_(None), 1))).label("left_out"),
        )
        .group_by(base.c.variant_id)
        .subquery()
    )  # fmt: skip
    facts = ctx.db.execute(
        select(answers, totals.c.observations, totals.c.latest, totals.c.left_out).join(
            totals, totals.c.variant_id == answers.c.variant_id
        )
    ).all()
    if not facts:
        return {}

    # Retail and wholesale prices are never mixed: the level with more businesses is used, wholesale on a tie.
    priced = (
        select(base.c.variant_id, base.c.price_level, base.c.net)
        .where(base.c.net.is_not(None))
        .distinct(base.c.variant_id, base.c.price_level, base.c.customer_id)
        .order_by(base.c.variant_id, base.c.price_level, base.c.customer_id, *newest)
        .subquery()
    )
    prices: dict[UUID, Any] = {}
    for row in ctx.db.execute(
        select(
            priced.c.variant_id,
            priced.c.price_level,
            func.count(),
            *(func.percentile_disc(p).within_group(priced.c.net) for p in (0.25, 0.5, 0.75)),
        ).group_by(priced.c.variant_id, priced.c.price_level)
    ):
        known = prices.get(row[0])
        if known is None or (row[2], row[1] == "wholesale") > (known[2], known[1] == "wholesale"):
            prices[row[0]] = row

    ids = [f.variant_id for f in facts]
    quotes: dict[UUID, list[QuoteOut]] = {}
    for q in sourcing.open_quotes(ctx, ids):
        quotes.setdefault(q.variant_id, []).append(q)
    ratings = {
        r.variant_id: RatingIn(competition=r.competition, handling=r.handling, note=r.note)
        for r in ctx.db.execute(select(ProductRating).where(ProductRating.tenant_id == t)).scalars()
    }
    names = {
        i: (f"{product}, {name}", category, unit)
        for i, product, name, category, unit in ctx.db.execute(
            select(Variant.id, Product.name, Variant.name, Category.name, Variant.base_unit_code)
            .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
            .join(Category, (Category.tenant_id == Product.tenant_id) & (Category.id == Product.category_id))
            .where(Variant.tenant_id == t, Variant.id.in_(ids))
        )
    }
    out = {}
    for f in facts:
        i = f.variant_id
        found = quotes.get(i, [])
        best = next(
            (q for q in found if q.landed_cost_per_unit is not None and q.meets_specification is not False),
            None,
        )
        p, rating = prices.get(i), ratings.get(i)
        label, category, unit = names[i]
        out[i] = _Product(
            label=label,
            category=category,
            base_unit=unit,
            evidence=Evidence(
                businesses=f.businesses,
                observations=f.observations,
                latest_visit=f.latest,
                net_price=scoring.quantize(p[4], "0.000001") if p else None,
                price_low=scoring.quantize(p[3], "0.000001") if p else None,
                price_high=scoring.quantize(p[5], "0.000001") if p else None,
                priced_businesses=p[2] if p else 0,
                monthly_demand=f.demand,
                demand_businesses=f.demand_businesses,
                willingness=f.willingness,
                frequency_points=f.frequency,
                commitments={"verbal": f.verbal, "written": f.written, "deposit": f.deposit},
                unit_cost=best.landed_cost_per_unit if best else None,
                minimum_order=best.minimum_order_units if best else None,
                lead_time_days=best.lead_time_days if best else None,
                competition=rating.competition if rating else None,
                handling=rating.handling if rating else None,
            ),
            price_level=p[1] if p else None,
            prices_left_out=f.left_out,
            quotes=found,
            quote=best,
            rating=rating,
        )
    return out


# --- Ranking --------------------------------------------------------------------------------------------


def _needed(amount: Decimal | None, contribution: Decimal) -> int | None:
    if amount is None or contribution <= 0:
        return None
    return int((amount / contribution).to_integral_value(ROUND_CEILING))


def _scenarios(e: Evidence, setup: SetupOut) -> dict[str, ScenarioOut] | None:
    out = {}
    for name, assumed in setup.scenarios:
        s = Scenario(**assumed.model_dump())
        p = scoring.project(e, s, setup.stock_days)
        if p is None or e.net_price is None or e.unit_cost is None:
            return None
        price = e.net_price * (100 + s.price_change_percent) / 100
        contribution = price - e.unit_cost * (100 + s.cost_change_percent) / 100
        fixed, target = setup.monthly_fixed_costs, setup.monthly_profit_target
        out[name] = ScenarioOut(
            units=p.units, revenue=p.revenue, cost_of_goods=p.cost_of_goods, gross_profit=p.gross_profit,
            capital_required=p.capital_required, monthly_return_percent=p.monthly_return_percent,
            break_even_units=_needed(fixed, contribution),
            target_units=_needed(None if target is None else target + (fixed or 0), contribution),
        )  # fmt: skip
    return out


def _flags(p: _Product, setup: SetupOut, margin: Decimal | None, scenarios: Any) -> list[str]:
    flags = []
    if p.prices_left_out:
        flags.append("prices_left_out")
    if not p.quotes:
        flags.append("no_open_quote")
    elif p.quote is None:
        flags.append("no_complete_quote")
    elif p.quote.meets_specification is None:
        flags.append("specification_unchecked")
    if margin is not None and margin <= 0:
        flags.append("no_profit")
    limit = setup.capital_available
    if scenarios and limit is not None and scenarios["base"].capital_required > limit:
        flags.append("exceeds_capital")
    return flags


def rank(
    ctx: TenantContext, *, days: int = 180, category_id: UUID | None = None, branch_id: UUID | None = None
) -> Ranking:
    now = datetime.now(UTC)
    setup = get_setup(ctx)
    weights = setup.weights.model_dump()
    products = _collect(ctx, setup, days, category_id, branch_id, now)
    largest = max((v for p in products.values() if (v := scoring.demand_value(p.evidence))), default=_D(0))
    base = Scenario(**setup.scenarios.base.model_dump())
    rows = []
    for variant_id, p in products.items():
        e = p.evidence
        points = scoring.component_points(e, scoring.project(e, base, setup.stock_days), largest)
        low, high, covered = scoring.total(points, weights)
        level, reasons = scoring.confidence(e, now)
        margin, spread = scoring.margin_percent(e.net_price, e.unit_cost), scoring.dispersion_percent(e)
        scenarios = _scenarios(e, setup)
        markup = None
        if e.net_price is not None and e.unit_cost:
            markup = scoring.quantize((e.net_price - e.unit_cost) / e.unit_cost * 100, "0.1")
        rows.append(
            OpportunityOut(
                rank=0, variant_id=variant_id, product=p.label, category=p.category, base_unit_code=p.base_unit,
                score=low, score_if_unknowns_are_perfect=high, coverage_percent=covered, confidence=level,
                confidence_reasons=reasons,
                components=[ComponentOut(name=c, weight=weights[c], points=v) for c, v in points.items()],
                missing=[c for c, v in points.items() if v is None],
                flags=_flags(p, setup, margin, scenarios), businesses=e.businesses, observations=e.observations,
                latest_visit=e.latest_visit, monthly_demand=e.monthly_demand, demand_businesses=e.demand_businesses,
                price_level=p.price_level, net_price=e.net_price, price_low=e.price_low, price_high=e.price_high,
                price_spread_percent=None if spread is None else scoring.quantize(spread, "0.1"),
                priced_businesses=e.priced_businesses,
                willingness=None if e.willingness is None else scoring.quantize(e.willingness, "0.1"),
                commitments=e.commitments, unit_cost=e.unit_cost,
                margin_percent=None if margin is None else scoring.quantize(margin, "0.1"), markup_percent=markup,
                supplier_name=p.quote.supplier_name if p.quote else None, quote_id=p.quote.id if p.quote else None,
                lead_time_days=e.lead_time_days, minimum_order_units=e.minimum_order, rating=p.rating,
                scenarios=scenarios,
            )
        )  # fmt: skip
    rows.sort(key=lambda r: (-r.score, -r.coverage_percent, r.product.lower(), str(r.variant_id)))
    for i, row in enumerate(rows, 1):
        row.rank = i
    return Ranking(
        calculated_at=now, formula_version=scoring.FORMULA_VERSION, setup_version=setup.version,
        base_currency=ctx.tenant.base_currency, days=days, total=len(rows), items=rows[:LIST_LIMIT],
    )  # fmt: skip


# --- Snapshots and export -------------------------------------------------------------------------------


def take_snapshot(ctx: TenantContext, body: SnapshotIn) -> UUID:
    ranking = rank(ctx, days=body.days, category_id=body.category_id, branch_id=body.branch_id)
    setup = get_setup(ctx)
    row = OpportunitySnapshot(
        id=uuid4(), tenant_id=ctx.tenant_id, name=body.name, formula_version=ranking.formula_version,
        setup_version=ranking.setup_version, created_by=ctx.user_id,
        payload={
            "filters": body.model_dump(mode="json", exclude={"name"}),
            "setup": setup.model_dump(mode="json"),
            "ranking": ranking.model_dump(mode="json"),
        },
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "opportunity.snapshot_taken", target=("opportunity_snapshot", row.id),
        changes={"name": body.name, "products": ranking.total},
    )  # fmt: skip
    return row.id


_EXPORT = (
    "rank", "product", "category", "score", "score_if_unknowns_are_perfect", "coverage_percent", "confidence",
    "businesses", "observations", "latest_visit", "base_unit_code", "monthly_demand", "price_level", "net_price",
    "price_low", "price_high", "unit_cost", "margin_percent", "markup_percent", "supplier_name", "lead_time_days",
    "minimum_order_units",
)  # fmt: skip


def export_csv(ctx: TenantContext, ranking: Ranking) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    names = [n for n, _ in DEFAULT_SETUP.scenarios]
    writer.writerow(
        [*_EXPORT, "currency", *(f"{n}_{x}" for n in names for x in ("gross_profit", "capital_required")),
         "missing", "flags", "note"]
    )  # fmt: skip
    note = "Estimates from surveys, not confirmed orders"
    for r in ranking.items:
        s = r.scenarios or {}
        figures = [
            getattr(s[n], x) if n in s else None for n in names for x in ("gross_profit", "capital_required")
        ]
        row = [*(getattr(r, f) for f in _EXPORT), ranking.base_currency, *figures]
        row += [" ".join(r.missing), " ".join(r.flags), note]
        # Figures are ours and may be negative; text is what somebody typed.
        writer.writerow([v if isinstance(v, int | Decimal) else audit.csv_safe(v) for v in row])
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "opportunity.exported", changes={"products": len(ranking.items)}
    )
    return out.getvalue()
