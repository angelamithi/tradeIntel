"""Amounts worked out by hand."""

from decimal import Decimal as D

import pytest

from app.domains.sales.pricing import Amount, line, part, reduce


@pytest.mark.parametrize(
    ("args", "includes", "net", "tax"),
    [
        ((3, 100, 0, 10), False, "300.00", "30.00"),
        ((3, 100, 5, 10), False, "285.00", "28.50"),  # 300 less 5% = 285
        ((3, 110, 0, 10), True, "300.00", "30.00"),
        ((1, 100, 0, 16), True, "86.21", "13.79"),  # 100 x 16 / 116 = 13.793
        ((7, "0.335", 0, 0), False, "2.35", "0.00"),  # 2.345 rounds up
        ((1, 100, 100, 10), False, "0.00", "0.00"),
    ],
)
def test_line(args, includes, net, tax):
    quantity, price, discount, percent = (D(str(x)) for x in args)
    assert line(quantity, price, discount, percent, includes_tax=includes) == Amount(D(net), D(tax))


def test_parts_add_up_to_the_whole():
    left, quantity, given = Amount(D("100.00"), D("16.00")), D(3), Amount()
    for _ in range(3):
        a = part(left, D(1), quantity)
        left, quantity, given = left - a, quantity - 1, given + a
    assert (left, given) == (Amount(D(0), D(0)), Amount(D("100.00"), D("16.00")))


def test_a_price_reduction_keeps_the_share_of_tax():
    left = Amount(D("200.00"), D("20.00"))
    assert reduce(left, D("22.00")) == Amount(D("20.00"), D("2.00"))
    assert reduce(left, D("220.00")) == left
    assert reduce(left, D("0.01")).total == D("0.01")
