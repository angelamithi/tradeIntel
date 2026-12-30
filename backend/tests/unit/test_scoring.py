"""The formula against figures worked out by hand."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from app.domains.opportunities import scoring as s

NOW = datetime(2026, 12, 1, tzinfo=UTC)
FULL = s.Evidence(
    businesses=6, observations=8, latest_visit=NOW - timedelta(days=3), net_price=D(50), price_low=D(45),
    price_high=D(55), priced_businesses=6, monthly_demand=D(1000), demand_businesses=5, willingness=D(4),
    frequency_points=D(85), unit_cost=D(35), minimum_order=D(2000), lead_time_days=30, competition=3, handling=5,
)  # fmt: skip
BASE = s.Scenario(D(10), D(0), D(0))


def test_projection_by_hand():
    p = s.project(FULL, BASE, stock_days=45)
    # 10 % of 1000 is 100 pieces: revenue 5000, cost 3500. 75 days of sales are 250 pieces, below the minimum order
    # of 2000, so 2000 x 35 = 70000 are tied up. 1500 / 70000 = 2.1 %.
    assert (p.units, p.revenue, p.cost_of_goods, p.gross_profit) == (D(100), D(5000), D(3500), D(1500))
    assert (p.capital_required, p.monthly_return_percent) == (D(70000), D("2.1"))
    big = s.project(FULL, s.Scenario(D(100), D(-10), D(10)), stock_days=60)
    # 1000 pieces at 45 and 38.50; 90 days of sales are 3000 pieces.
    assert (big.gross_profit, big.capital_required) == (D(6500), D(115500))


def test_component_points_by_hand():
    p = s.component_points(FULL, s.project(FULL, BASE, 45), largest_demand_value=D(100_000))
    assert p == {
        "demand": D(50),  # 1000 x 50 of 100000
        "margin": D(60),  # 30 % of 50 %
        "willingness": D(75),
        "frequency": D(85),
        "competition": D(50),
        "capital": D(7),  # 2.1 of 30
        "handling": D(100),
    }
    # 12.5 + 15 + 11.25 + 8.5 + 5 + 0.7 + 5
    assert s.total(p, s.DEFAULT_WEIGHTS) == (D("58.0"), D("58.0"), 100)


def test_unknown_parts_lower_the_score_and_are_never_filled_in():
    e = s.Evidence(businesses=6, latest_visit=NOW, willingness=D(5))
    p = s.component_points(e, s.project(e, BASE, 45), D(0))
    assert [c for c, v in p.items() if v is not None] == ["willingness"]
    assert s.total(p, s.DEFAULT_WEIGHTS) == (D("15.0"), D("100.0"), 15)


@pytest.mark.parametrize(
    ("price", "cost", "margin"),
    [
        (D(50), D(35), D(30)),
        (D(0), D(35), None),
        (None, D(1), None),
        (D(1), None, None),
        (D(10), D(20), D(-100)),
    ],
)
def test_margin_edges(price, cost, margin):
    assert s.margin_percent(price, cost) == margin


def test_loss_scores_zero_not_negative():
    e = s.Evidence(
        net_price=D(10), unit_cost=D(20), monthly_demand=D(5), minimum_order=D(1), lead_time_days=0
    )
    p = s.component_points(e, s.project(e, BASE, 30), D(50))
    assert (p["margin"], p["capital"]) == (D(0), D(0))


def test_confidence():
    assert s.confidence(FULL, NOW) == ("medium", ["under_15_businesses"])
    weak = s.Evidence(
        businesses=2,
        latest_visit=NOW - timedelta(days=100),
        net_price=D(10),
        price_low=D(5),
        price_high=D(15),
    )
    assert s.confidence(weak, NOW) == ("low", ["few_businesses", "old_visits", "wide_prices"])
    assert s.confidence(s.Evidence(businesses=15, latest_visit=NOW), NOW) == ("high", [])


def test_default_weights_match_the_specification():
    assert list(s.DEFAULT_WEIGHTS.values()) == [25, 25, 15, 10, 10, 10, 5]
