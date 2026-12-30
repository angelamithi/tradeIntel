"""Prices, discounts and taxes of sales: pure functions on Decimal. Explained in docs/sales.md."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

CENT, ZERO, HUNDRED = Decimal("0.01"), Decimal(0), Decimal(100)


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


@dataclass(frozen=True)
class Amount:
    net: Decimal = ZERO
    tax: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.net + self.tax

    def __add__(self, other: "Amount") -> "Amount":
        return Amount(self.net + other.net, self.tax + other.tax)

    def __sub__(self, other: "Amount") -> "Amount":
        return Amount(self.net - other.net, self.tax - other.tax)


def line(
    quantity: Decimal,
    unit_price: Decimal,
    discount_percent: Decimal,
    tax_percent: Decimal,
    *,
    includes_tax: bool,
) -> Amount:
    """One line. Discount first, then tax. Rounded to the cent per line, so a document is the sum of its
    lines."""
    price = money(quantity * unit_price * (HUNDRED - discount_percent) / HUNDRED)
    if includes_tax:
        tax = money(price * tax_percent / (HUNDRED + tax_percent))
        return Amount(price - tax, tax)
    return Amount(price, money(price * tax_percent / HUNDRED))


def part(left: Amount, quantity: Decimal, quantity_left: Decimal) -> Amount:
    """The share of a quantity. The last units take what is left, so nothing remains or is given twice."""
    if quantity == quantity_left:
        return left
    return Amount(money(left.net * quantity / quantity_left), money(left.tax * quantity / quantity_left))


def reduce(left: Amount, total: Decimal) -> Amount:
    """Split a price reduction, given with tax, in the proportion of the line."""
    if total == left.total:
        return left
    net = money(total * left.net / left.total)
    return Amount(net, total - net)
