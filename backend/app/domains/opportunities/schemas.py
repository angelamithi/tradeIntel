from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.domains.tenancy.schemas import Name

Weight = Annotated[int, Field(ge=0, le=100)]
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]
Score = Annotated[int, Field(ge=1, le=5)]
Change = Annotated[Decimal, Field(ge=-90, le=300, max_digits=6, decimal_places=2)]


class Weights(BaseModel):
    demand: Weight
    margin: Weight
    willingness: Weight
    frequency: Weight
    competition: Weight
    capital: Weight
    handling: Weight

    @model_validator(mode="after")
    def _sum(self) -> Self:
        if sum(self.model_dump().values()) != 100:
            raise ValueError("the weights must add up to 100")
        return self


class ScenarioIn(BaseModel):
    share_percent: Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]
    price_change_percent: Change
    cost_change_percent: Change


class Scenarios(BaseModel):
    conservative: ScenarioIn
    base: ScenarioIn
    optimistic: ScenarioIn

    @model_validator(mode="after")
    def _order(self) -> Self:
        if not self.conservative.share_percent <= self.base.share_percent <= self.optimistic.share_percent:
            raise ValueError("the share must not fall from conservative to base to optimistic")
        return self


class SetupIn(BaseModel):
    version: Annotated[int, Field(ge=0)]
    weights: Weights
    scenarios: Scenarios
    sales_tax_percent: Annotated[Decimal, Field(ge=0, le=100, max_digits=6, decimal_places=3)] | None
    stock_days: Annotated[int, Field(ge=1, le=365)]
    capital_available: Money | None
    monthly_profit_target: Money | None
    monthly_fixed_costs: Money | None


class SetupOut(SetupIn):
    formula_version: int
    changed_at: datetime | None


class RatingIn(BaseModel):
    competition: Score | None  # 1 weak, 5 strong
    handling: Score | None  # 1 hard to ship and store, 5 easy
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class ComponentOut(BaseModel):
    name: str
    weight: int
    points: Decimal | None  # 0 to 100, null when unknown


class ScenarioOut(BaseModel):
    """One month. An estimate built on survey answers and assumptions, not a forecast."""

    units: Decimal
    revenue: Decimal
    cost_of_goods: Decimal
    gross_profit: Decimal
    capital_required: Decimal
    monthly_return_percent: Decimal | None
    break_even_units: int | None  # To cover the monthly fixed costs with this product alone
    target_units: int | None  # To reach the monthly profit target as well


class OpportunityOut(BaseModel):
    rank: int
    variant_id: UUID
    product: str
    category: str
    base_unit_code: str
    score: Decimal  # Lowest possible score: unknown parts count as zero
    score_if_unknowns_are_perfect: Decimal
    coverage_percent: int
    confidence: Literal["low", "medium", "high"]
    confidence_reasons: list[str]
    components: list[ComponentOut]
    missing: list[str]
    flags: list[str]
    businesses: int
    observations: int
    latest_visit: datetime | None
    monthly_demand: Decimal | None
    demand_businesses: int
    price_level: str | None
    net_price: Decimal | None
    price_low: Decimal | None
    price_high: Decimal | None
    price_spread_percent: Decimal | None
    priced_businesses: int
    willingness: Decimal | None
    commitments: dict[str, int]
    unit_cost: Decimal | None
    margin_percent: Decimal | None
    markup_percent: Decimal | None
    supplier_name: str | None
    quote_id: UUID | None
    lead_time_days: int | None
    minimum_order_units: Decimal | None
    rating: RatingIn | None
    scenarios: dict[str, ScenarioOut] | None


class Ranking(BaseModel):
    calculated_at: datetime
    formula_version: int
    setup_version: int
    base_currency: str
    days: int
    total: int  # Products with approved surveys. At most 200 of them are listed
    items: list[OpportunityOut]


class SnapshotIn(BaseModel):
    name: Name
    days: Annotated[int, Field(ge=1, le=365)] = 180
    category_id: UUID | None = None
    branch_id: UUID | None = None


class SnapshotRow(BaseModel):
    id: UUID
    name: str
    formula_version: int
    setup_version: int
    products: int
    created_by_name: str | None
    created_at: datetime


class SnapshotOut(SnapshotRow):
    setup: SetupOut
    ranking: Ranking
