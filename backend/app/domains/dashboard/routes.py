"""The start page. Each part appears only for people who may see the records behind it."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import case, func, select

from app.api.deps import require
from app.domains.catalogue.models import Product, Variant
from app.domains.dashboard.finance import FinancePart, finance
from app.domains.dashboard.sales import SalesPart, sales
from app.domains.dashboard.stock import StockPart, stock
from app.domains.dashboard.supply import SupplyPart, supply
from app.domains.opportunities import service as opportunities
from app.domains.research import service as research
from app.domains.research.models import Observation, Survey
from app.security import slow
from app.security.authz import TenantContext

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class Week(BaseModel):
    week: date  # Monday
    businesses: int


class ProductPrices(BaseModel):
    variant_id: UUID
    product: str
    base_unit_code: str
    price_level: str
    tax_basis: str
    lowest: Decimal
    median: Decimal
    highest: Decimal
    businesses: int


class ResearchPart(BaseModel):
    """Answers from surveys. Estimates and intentions of buyers, not sales."""

    own_only: bool
    waiting: int
    rejected: int
    approved: int
    businesses: int
    interested_businesses: int  # Willingness 4 or 5 for at least one product
    commitments: dict[str, int]
    latest_visit: datetime | None
    weeks: list[Week]
    prices: list[ProductPrices]


class TopOpportunity(BaseModel):
    variant_id: UUID
    product: str
    score: Decimal
    coverage_percent: int
    confidence: str
    margin_percent: Decimal | None


class OpportunityPart(BaseModel):
    ranked: int
    top: list[TopOpportunity]


class Dashboard(BaseModel):
    calculated_at: datetime
    base_currency: str
    days: int
    research: ResearchPart | None
    opportunities: OpportunityPart | None
    supply: SupplyPart | None
    stock: StockPart | None
    sales: SalesPart | None
    finance: FinancePart | None


def _research(
    ctx: TenantContext, since: datetime, category_id: UUID | None, branch_id: UUID | None
) -> ResearchPart:
    db = ctx.db
    surveys = [Survey.tenant_id == ctx.tenant_id, Survey.visited_at >= since, research.visible(ctx)]
    if branch_id:
        surveys.append(Survey.branch_id == branch_id)
    current = [Observation.tenant_id == ctx.tenant_id, Observation.superseded_at.is_(None)]
    if category_id:
        current.append(Observation.category_id == category_id)
        surveys.append(Survey.id.in_(select(Observation.survey_id).where(*current)))
    counts = {
        s: n
        for s, n in db.execute(select(Survey.status, func.count()).where(*surveys).group_by(Survey.status))
    }
    approved = [*surveys, Survey.status == "approved"]
    businesses, latest = db.execute(
        select(func.count(Survey.customer_id.distinct()), func.max(Survey.visited_at)).where(*approved)
    ).one()

    def observed(*columns: Any) -> Any:
        return (
            select(*columns)
            .select_from(Observation)
            .join(Survey, (Survey.tenant_id == Observation.tenant_id) & (Survey.id == Observation.survey_id))
            .where(*current, *approved)
        )

    def customers_with(condition: Any) -> Any:
        return func.count(case((condition, Survey.customer_id)).distinct())

    kinds = ("verbal", "written", "deposit")
    interested, *promised = db.execute(
        observed(
            customers_with(Observation.willingness >= 4),
            *(customers_with(Observation.commitment == k) for k in kinds),
        )
    ).one()
    week = func.date_trunc("week", Survey.visited_at, ctx.tenant.timezone)
    weeks = db.execute(
        select(week, func.count(Survey.customer_id.distinct())).where(*approved).group_by(week).order_by(week)
    ).all()
    zone = ZoneInfo(ctx.tenant.timezone)
    price = Observation.normal_buying_price
    count = func.count(Survey.customer_id.distinct())
    group = (
        Variant.id,
        Product.name,
        Variant.name,
        Variant.base_unit_code,
        Observation.price_level,
        Observation.tax_basis,
    )
    prices = db.execute(
        observed(
            *group, func.min(price), func.percentile_disc(0.5).within_group(price), func.max(price), count
        )
        .join(Variant, (Variant.tenant_id == Observation.tenant_id) & (Variant.id == Observation.variant_id))
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(price.is_not(None), Observation.base_currency == ctx.tenant.base_currency)
        .group_by(*group)
        .order_by(
            count.desc(), func.lower(Product.name), Variant.id, Observation.price_level, Observation.tax_basis
        )
        .limit(8)
    ).all()
    return ResearchPart(
        own_only=not ctx.grants.has_somewhere("survey:read_all"),
        waiting=counts.get("submitted", 0), rejected=counts.get("rejected", 0), approved=counts.get("approved", 0),
        businesses=businesses, interested_businesses=interested, commitments=dict(zip(kinds, promised, strict=True)),
        latest_visit=latest,
        weeks=[Week(week=w.astimezone(zone).date(), businesses=n) for w, n in weeks],
        prices=[
            ProductPrices(
                variant_id=i, product=f"{product}, {name}", base_unit_code=unit, price_level=level, tax_basis=basis,
                lowest=low, median=mid, highest=high, businesses=n,
            )
            for i, product, name, unit, level, basis, low, mid, high, n in prices
        ],
    )  # fmt: skip


@router.get("")
def get_dashboard(
    ctx: Annotated[TenantContext, require("tenant:read_own", "survey:read_all")],
    days: Annotated[int, Query(ge=7, le=365)] = 90,
    category_id: UUID | None = None,
    branch_id: UUID | None = None,
) -> Dashboard:
    """Figures of the last `days` days. Finance appears once the books were started.

    With very many surveys the figures can be up to a minute old. `calculated_at` says when they were worked out.
    """
    name = f"dashboard:{days}:{category_id}:{branch_id}"
    return slow.keep(ctx, name, Dashboard, lambda: _calculate(ctx, days, category_id, branch_id))


def _calculate(ctx: TenantContext, days: int, category_id: UUID | None, branch_id: UUID | None) -> Dashboard:
    now = datetime.now(UTC)
    grants = ctx.grants
    part = None
    if grants.has_somewhere("survey:read_all") or grants.has("survey:read_own"):
        part = _research(ctx, now - timedelta(days=days), category_id, branch_id)
    best = None
    if grants.has("opportunity:read_all"):
        ranking = opportunities.rank(ctx, days=days, category_id=category_id, branch_id=branch_id)
        best = OpportunityPart(
            ranked=ranking.total,
            top=[
                TopOpportunity(**r.model_dump(include=set(TopOpportunity.model_fields)))
                for r in ranking.items[:5]
            ],
        )
    return Dashboard(
        calculated_at=now,
        base_currency=ctx.tenant.base_currency,
        days=days,
        research=part,
        opportunities=best,
        supply=supply(ctx) if grants.has("shipment:read_all") else None,
        stock=stock(ctx) if grants.has_somewhere("stock:read_all") else None,
        sales=sales(ctx, days) if grants.has("sale:read") else None,
        finance=finance(ctx, days) if grants.has("accounting:read") else None,
    )
