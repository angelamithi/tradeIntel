"""Landed cost against figures worked out by hand, and properties that must hold for any input."""

import random
from decimal import Decimal as D
from uuid import uuid4

import pytest

from app.domains.imports.costing import CannotAllocate, Charge, Item, allocate, cost

ORDER = uuid4()


def item(goods, shipped, accepted, **kw):
    return Item(
        uuid4(), kw.pop("order", ORDER), D(goods), D(shipped), None if accepted is None else D(accepted), **kw
    )


def test_allocation_by_hand():
    # 100 over three equal parts: 33.33 each, and the cent left over goes to the first.
    assert allocate(D(100), [D(1)] * 3) == [D("33.34"), D("33.33"), D("33.33")]
    # 10 x 1/7, 2/7, 4/7 = 1.428, 2.857, 5.714: rounded down 9.98, two cents to the largest remainders.
    assert allocate(D(10), [D(1), D(2), D(4)]) == [D("1.43"), D("2.86"), D("5.71")]
    assert allocate(D("0.01"), [D(1), D(5)]) == [D(0), D("0.01")]


def test_allocation_always_adds_up():
    rnd = random.Random(4)
    for _ in range(3000):
        weights = [D(rnd.randint(0, 10**6)) / 1000 for _ in range(rnd.randint(1, 25))]
        total = D(rnd.randint(0, 10**9)) / 100
        if not sum(weights):
            continue
        parts = allocate(total, weights)
        assert sum(parts) == total
        for p, w in zip(parts, weights, strict=True):
            assert abs(p - total * w / sum(weights)) < D("0.01")


def test_landed_cost_by_hand():
    a = item("60000", "1000", "950", weight=D(100))
    b = item("40000", "500", "500", weight=D(300))
    freight, duty = Charge(uuid4(), D(8000), "weight"), Charge(uuid4(), D(10000), "value")
    x, y = cost([a, b], [freight, duty], "absorb")
    # Freight 2000 and 6000 by weight, duty 6000 and 4000 by value.
    assert (x.charges, y.charges) == (D(8000), D(10000))
    # 68000 carried by the 950 good units.
    assert (x.unit_cost, x.written_off, x.loss_percent) == (D("71.578947"), D(0), D(5))
    assert (y.unit_cost, y.loss_percent) == (D(100), D(0))
    x, _ = cost([a, b], [freight, duty], "expense")
    # 5 % of 68000 is written off, and good units keep 68 each.
    assert (x.written_off, x.inventory_value, x.unit_cost) == (D(3400), D(64600), D(68))


def test_charge_for_one_order_only():
    other = uuid4()
    a, b = item("100", "10", "10"), item("100", "10", "10", order=other)
    x, y = cost([a, b], [Charge(uuid4(), D(50), "value", other)], "absorb")
    assert (x.charges, y.charges) == (D(0), D(50))


def test_everything_lost_and_nothing_received_yet():
    lost, coming = cost([item("100", "10", "0"), item("100", "10", None)], [], "absorb")
    assert (lost.unit_cost, lost.written_off, lost.inventory_value) == (None, D(100), D(0))
    assert (coming.unit_cost, coming.loss_percent) == (D(10), D(0))


def test_more_accepted_than_shipped_lowers_the_unit_cost():
    (x,) = cost([item("100", "10", "12")], [], "expense")
    assert (x.unit_cost, x.loss_percent, x.written_off) == (D("8.333333"), D(0), D(0))


@pytest.mark.parametrize("method", ["weight", "volume", "value"])
def test_missing_figures_stop_the_allocation(method):
    with pytest.raises(CannotAllocate):
        cost([item("0", "10", "10")], [Charge(uuid4(), D(50), method)], "absorb")
