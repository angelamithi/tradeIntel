"""Landed cost: pure functions on Decimal. A change of a rule needs a new FORMULA_VERSION.

Explained for users and accountants in docs/landed-cost.md.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from uuid import UUID

FORMULA_VERSION = 1
CENT, MICRO, ZERO = Decimal("0.01"), Decimal("0.000001"), Decimal(0)
# From this share of lost or refused goods, somebody has to write down how the loss is treated.
ABNORMAL_LOSS_PERCENT = Decimal(2)

# What the seller already pays for under each delivery term. Charging it again would count it twice.
INCLUDED: dict[str, frozenset[str]] = {
    "EXW": frozenset(),
    "LOCAL": frozenset(),
    "FCA": frozenset({"origin_handling"}),
    "FAS": frozenset({"origin_handling"}),
    "FOB": frozenset({"origin_handling"}),
    "CFR": frozenset({"origin_handling", "freight"}),
    "CPT": frozenset({"origin_handling", "freight"}),
    "CIF": frozenset({"origin_handling", "freight", "insurance"}),
    "CIP": frozenset({"origin_handling", "freight", "insurance"}),
    "DAP": frozenset({"origin_handling", "freight", "local_transport"}),
    "DPU": frozenset({"origin_handling", "freight", "local_transport"}),
    "DDP": frozenset({"origin_handling", "freight", "local_transport", "duty", "levy", "clearance"}),
}


class CannotAllocate(Exception):
    """The method needs figures that are missing, such as weights."""


@dataclass(frozen=True)
class Item:
    id: UUID
    order_id: UUID
    goods: Decimal  # Base currency, two decimals
    shipped: Decimal
    accepted: Decimal | None  # None before anything was received
    weight: Decimal | None = None
    volume: Decimal | None = None


@dataclass(frozen=True)
class Charge:
    id: UUID
    base_amount: Decimal
    allocation: str
    order_id: UUID | None = None


@dataclass
class Line:
    item: Item
    shares: dict[UUID, Decimal] = field(default_factory=dict)
    charges: Decimal = ZERO
    total: Decimal = ZERO
    written_off: Decimal = ZERO
    inventory_value: Decimal = ZERO
    unit_cost: Decimal | None = None
    loss_percent: Decimal = ZERO


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def allocate(total: Decimal, weights: Sequence[Decimal]) -> list[Decimal]:
    """Split an amount to the cent so that the parts add up exactly.

    Each part is rounded down. The cents left over go to the parts that lost most, the earlier one on a tie.
    """
    whole = sum(weights, ZERO)
    if whole <= 0:
        raise CannotAllocate
    exact = [total * w / whole for w in weights]
    parts = [e.quantize(CENT, ROUND_FLOOR) for e in exact]
    left = int((total - sum(parts, ZERO)) / CENT)
    for i in sorted(range(len(parts)), key=lambda i: (parts[i] - exact[i], i))[:left]:
        parts[i] += CENT
    return parts


def _weight(item: Item, method: str) -> Decimal:
    value = {
        "value": item.goods, "quantity": item.shipped, "weight": item.weight, "volume": item.volume,
    }[method]  # fmt: skip
    if value is None:
        raise CannotAllocate
    return value


def cost(items: Sequence[Item], charges: Sequence[Charge], loss_treatment: str) -> list[Line]:
    """Landed cost per accepted unit.

    absorb: the good units carry the whole cost, so their unit cost rises.
    expense: the cost of lost and refused units is written off, and good units keep the cost per shipped unit.
    Before anything is received, the shipped quantity stands in for the accepted one.
    """
    lines = [Line(i) for i in items]
    for c in charges:
        part = [line for line in lines if c.order_id in (None, line.item.order_id)]
        if not part:
            raise CannotAllocate
        shares = allocate(c.base_amount, [_weight(line.item, c.allocation) for line in part])
        for line, share in zip(part, shares, strict=True):
            line.shares[c.id] = share
            line.charges += share
    for line in lines:
        i = line.item
        accepted = i.shipped if i.accepted is None else i.accepted
        lost = max(i.shipped - accepted, ZERO)
        line.total = i.goods + line.charges
        line.loss_percent = (lost / i.shipped * 100).quantize(CENT, ROUND_HALF_UP)
        if accepted == 0:
            # Nothing arrived in usable condition, so there is no unit that could carry the cost.
            line.written_off = line.total
        elif loss_treatment == "expense":
            line.written_off = money(line.total * lost / i.shipped)
        line.inventory_value = line.total - line.written_off
        if accepted > 0:
            line.unit_cost = (line.inventory_value / accepted).quantize(MICRO, ROUND_HALF_UP)
    return lines
