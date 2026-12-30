"""What issued goods cost under each method an organisation can choose. Pure functions on Decimal.

Nothing books stock yet (Phase 5). The rules and their limits are in docs/stock-costing.md.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

CostingMethod = Literal["fifo", "weighted_average"]
CENT, ZERO = Decimal("0.01"), Decimal(0)


class NotEnoughStock(Exception):
    """More is issued than there is, so part of it would have no cost."""


@dataclass(frozen=True)
class Layer:
    """Goods that came in together, with their landed cost. The oldest layer comes first in a list."""

    quantity: Decimal
    value: Decimal

    def __post_init__(self) -> None:
        if self.quantity <= 0 or self.value < 0:
            raise ValueError("A layer needs a quantity above zero and a value of zero or more")


def issue(method: CostingMethod, layers: Sequence[Layer], quantity: Decimal) -> tuple[Decimal, list[Layer]]:
    """The cost of the issued goods and what is left. Together they are always worth what was there before."""
    if quantity <= 0:
        raise ValueError("Issue a quantity above zero")
    if quantity > sum((x.quantity for x in layers), ZERO):
        raise NotEnoughStock
    if method == "weighted_average":
        # Moving average: everything on hand counts as one layer.
        layers = [Layer(sum((x.quantity for x in layers), ZERO), sum((x.value for x in layers), ZERO))]
    cost, left = ZERO, []
    for x in layers:
        take = min(quantity, x.quantity)
        quantity -= take
        if take == x.quantity:
            cost += x.value  # Emptied, so any odd cent goes with it.
            continue
        part = (x.value * take / x.quantity).quantize(CENT, ROUND_HALF_UP)
        cost += part
        left.append(Layer(x.quantity - take, x.value - part))
    return cost, left
