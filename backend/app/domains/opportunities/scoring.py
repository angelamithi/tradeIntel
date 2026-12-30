"""The scoring formula: pure functions on Decimal, without database access or AI.

Any change to a rule or constant here needs a new FORMULA_VERSION, because snapshots record it. The rules are
explained for users in docs/opportunity-scoring.md.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

FORMULA_VERSION = 1

COMPONENTS = ("demand", "margin", "willingness", "frequency", "competition", "capital", "handling")
DEFAULT_WEIGHTS = {
    "demand": 25,
    "margin": 25,
    "willingness": 15,
    "frequency": 10,
    "competition": 10,
    "capital": 10,
    "handling": 5,
}
# Full marks are given at these values.
FULL_MARGIN = Decimal(50)  # percent
FULL_MONTHLY_RETURN = Decimal(30)  # gross profit per month as percent of the capital it ties up
FREQUENCY_POINTS = {
    "daily": 100,
    "weekly": 85,
    "fortnightly": 70,
    "monthly": 50,
    "quarterly": 25,
    "rarely": 0,
}

ZERO, HUNDRED, THIRTY = Decimal(0), Decimal(100), Decimal(30)


def quantize(value: Decimal, places: str) -> Decimal:
    return value.quantize(Decimal(places), ROUND_HALF_UP)


def money(value: Decimal) -> Decimal:
    return quantize(value, "0.01")


def _points(value: Decimal) -> Decimal:
    return quantize(min(max(value, ZERO), HUNDRED), "0.1")


@dataclass(frozen=True)
class Scenario:
    """What people assume about the share of surveyed demand to be won, prices and costs."""

    share_percent: Decimal
    price_change_percent: Decimal
    cost_change_percent: Decimal


@dataclass(frozen=True)
class Evidence:
    """Facts from approved surveys and quotes. None means that it is not known."""

    businesses: int = 0
    observations: int = 0
    latest_visit: datetime | None = None
    net_price: Decimal | None = None  # median, without tax, per base unit
    price_low: Decimal | None = None  # first quartile
    price_high: Decimal | None = None  # third quartile
    priced_businesses: int = 0
    monthly_demand: Decimal | None = None  # base units, sum of the businesses asked
    demand_businesses: int = 0
    willingness: Decimal | None = None  # 1 to 5
    frequency_points: Decimal | None = None
    commitments: dict[str, int] = field(default_factory=dict)
    unit_cost: Decimal | None = None  # estimated landed cost of the best quote
    minimum_order: Decimal | None = None  # base units
    lead_time_days: int | None = None
    competition: int | None = None  # 1 weak to 5 strong
    handling: int | None = None  # 1 hard to 5 easy


@dataclass(frozen=True)
class Projection:
    units: Decimal
    revenue: Decimal
    cost_of_goods: Decimal
    gross_profit: Decimal
    capital_required: Decimal
    monthly_return_percent: Decimal | None


def margin_percent(price: Decimal | None, cost: Decimal | None) -> Decimal | None:
    if price is None or cost is None or price <= 0:
        return None
    return (price - cost) / price * HUNDRED


def dispersion_percent(e: Evidence) -> Decimal | None:
    """Spread of the middle half of the prices, as percent of the median."""
    if e.net_price is None or e.price_low is None or e.price_high is None or e.net_price <= 0:
        return None
    return (e.price_high - e.price_low) / e.net_price * HUNDRED


def project(e: Evidence, s: Scenario, stock_days: int) -> Projection | None:
    """One month in a scenario. None when demand, price or cost is unknown: nothing is filled in."""
    if e.monthly_demand is None or e.net_price is None or e.unit_cost is None or e.minimum_order is None:
        return None
    units = e.monthly_demand * s.share_percent / HUNDRED
    price = e.net_price * (HUNDRED + s.price_change_percent) / HUNDRED
    cost = e.unit_cost * (HUNDRED + s.cost_change_percent) / HUNDRED
    revenue, goods = units * price, units * cost
    # Money is tied up from paying the supplier until the stock is sold, at least for one minimum order.
    cycle = Decimal((e.lead_time_days or 0) + stock_days)
    capital = max(e.minimum_order, units * cycle / THIRTY) * cost
    return Projection(
        units=quantize(units, "0.01"),
        revenue=money(revenue),
        cost_of_goods=money(goods),
        gross_profit=money(revenue - goods),
        capital_required=money(capital),
        monthly_return_percent=quantize((revenue - goods) / capital * HUNDRED, "0.1")
        if capital > 0
        else None,
    )


def component_points(
    e: Evidence, base: Projection | None, largest_demand_value: Decimal
) -> dict[str, Decimal | None]:
    """0 to 100 for each component, or None when there is no information. Higher is always better."""
    points: dict[str, Decimal | None] = dict.fromkeys(COMPONENTS)
    value = demand_value(e)
    if value is not None and largest_demand_value > 0:
        points["demand"] = _points(value / largest_demand_value * HUNDRED)
    margin = margin_percent(e.net_price, e.unit_cost)
    if margin is not None:
        points["margin"] = _points(margin / FULL_MARGIN * HUNDRED)
    if e.willingness is not None:
        points["willingness"] = _points((e.willingness - 1) / 4 * HUNDRED)
    if e.frequency_points is not None:
        points["frequency"] = _points(e.frequency_points)
    if e.competition is not None:
        points["competition"] = _points(Decimal(5 - e.competition) / 4 * HUNDRED)
    if base is not None and base.monthly_return_percent is not None:
        points["capital"] = _points(base.monthly_return_percent / FULL_MONTHLY_RETURN * HUNDRED)
    if e.handling is not None:
        points["handling"] = _points(Decimal(e.handling - 1) / 4 * HUNDRED)
    return points


def demand_value(e: Evidence) -> Decimal | None:
    """Monthly demand in money, so that pieces, rolls and kilograms can be compared."""
    if e.monthly_demand is None or e.net_price is None:
        return None
    return e.monthly_demand * e.net_price


def total(points: dict[str, Decimal | None], weights: dict[str, int]) -> tuple[Decimal, Decimal, int]:
    """Lowest and highest possible score, and the percentage of the weights that is backed by information.

    A missing component counts as 0 in the lowest and as 100 in the highest score. The ranking uses the
    lowest, so a product never ranks high because little is known about it.
    """
    known = sum((p * weights[c] for c, p in points.items() if p is not None), ZERO) / HUNDRED
    covered = sum(weights[c] for c, p in points.items() if p is not None)
    return quantize(known, "0.1"), quantize(known + HUNDRED - covered, "0.1"), covered


def confidence(e: Evidence, now: datetime) -> tuple[str, list[str]]:
    reasons = []
    if e.businesses < 5:
        reasons.append("few_businesses")
    if e.latest_visit is None or (now - e.latest_visit).days > 90:
        reasons.append("old_visits")
    spread = dispersion_percent(e)
    if spread is not None and spread > 50:
        reasons.append("wide_prices")
    if reasons:
        return "low", reasons
    return ("high", []) if e.businesses >= 15 else ("medium", ["under_15_businesses"])
