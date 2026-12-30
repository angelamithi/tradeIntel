from decimal import Decimal as D
from random import Random
from typing import get_args

import pytest

from app.domains.inventory.valuation import CostingMethod, Layer, NotEnoughStock, issue

METHODS = get_args(CostingMethod)
# 100 bought at 20, then 100 at 26.
STOCK = [Layer(D(100), D(2000)), Layer(D(100), D(2600))]


def test_both_methods_by_hand():
    # FIFO: 100 x 20 + 50 x 26 = 3300. The 50 left cost 26 each.
    assert issue("fifo", STOCK, D(150)) == (D(3300), [Layer(D(50), D(1300))])
    # Average: 4600 / 200 = 23 each.
    assert issue("weighted_average", STOCK, D(150)) == (D(3450), [Layer(D(50), D(1150))])


def test_the_average_moves_with_the_next_delivery():
    _, left = issue("weighted_average", STOCK, D(150))
    # 50 at 23 and 50 at 29 make 26.
    cost, left = issue("weighted_average", [*left, Layer(D(50), D(1450))], D(10))
    assert cost == 260 and left == [Layer(D(90), D(2340))]


def test_the_methods_agree_when_the_cost_never_changes():
    same = [Layer(D(10), D(50)), Layer(D(30), D(150))]
    assert issue("fifo", same, D(25))[0] == issue("weighted_average", same, D(25))[0] == 125


@pytest.mark.parametrize("method", METHODS)
def test_no_cent_is_lost(method):
    random = Random(7)
    for _ in range(300):
        layers = [
            Layer(D(random.randint(1, 9999)) / 1000, D(random.randint(0, 99999)) / 100)
            for _ in range(random.randint(1, 5))
        ]
        value, spent = sum(x.value for x in layers), D(0)
        for _ in range(6):
            cost, layers = issue(method, layers, sum(x.quantity for x in layers) * random.randint(1, 9) / 10)
            spent += cost
            assert cost >= 0 and spent + sum(x.value for x in layers) == value
        cost, layers = issue(method, layers, sum(x.quantity for x in layers))
        assert spent + cost == value and layers == []


@pytest.mark.parametrize("method", METHODS)
def test_impossible_issues_are_refused(method):
    with pytest.raises(NotEnoughStock):
        issue(method, STOCK, D("200.001"))
    with pytest.raises(NotEnoughStock):
        issue(method, [], D(1))
    for quantity in (D(0), D(-1)):
        with pytest.raises(ValueError):
            issue(method, STOCK, quantity)
    with pytest.raises(ValueError):
        Layer(D(0), D(5))
