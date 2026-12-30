"""The only code that changes stock.

Rules:
- A `Ledger` locks the stock items of all its products at once, in order of their ID. Lock shipments, orders,
  transfers, counts and so on before creating one, and nothing but new rows after it.
- Every change of a balance or value writes a movement in the same transaction. For each product, the
  movements add up
  to `stock_items`, and for each batch and bin to `stock_balances`. `service.reconcile` checks this.
- Nothing goes below zero or touches what is reserved. The database refuses it too.
"""

from collections.abc import Iterable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import Conflict
from app.domains.inventory.models import (
    Bin,
    StockBalance,
    StockBatch,
    StockItem,
    StockMovement,
    Warehouse,
)
from app.domains.inventory.valuation import CostingMethod, Layer, issue
from app.domains.tenancy.models import Tenant
from app.security.authz import TenantContext

CENT, ZERO = Decimal("0.01"), Decimal(0)


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


class Ledger:
    def __init__(
        self,
        ctx: TenantContext,
        variant_ids: Iterable[UUID],
        *,
        kind: str,
        reference: tuple[str, UUID, str],
        note: str = "",
    ) -> None:
        self.ctx, self.kind, self.reference, self.note = ctx, kind, reference, note
        ids = sorted(set(variant_ids))
        # Held to the end, so that the costing method and base currency cannot change under a posting.
        self.method = cast(
            CostingMethod,
            ctx.db.execute(
                select(Tenant.stock_costing).where(Tenant.id == ctx.tenant_id).with_for_update(read=True)
            ).scalar_one(),
        )
        if ids:
            ctx.db.execute(
                insert(StockItem)
                .values([{"tenant_id": ctx.tenant_id, "variant_id": i} for i in ids])
                .on_conflict_do_nothing()
            )
        self.items = {
            i.variant_id: i
            for i in ctx.db.execute(
                select(StockItem)
                .where(StockItem.tenant_id == ctx.tenant_id, StockItem.variant_id.in_(ids))
                .order_by(StockItem.variant_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).scalars()
        }

    # --- Reading under the lock ---

    def batch(self, batch_id: UUID) -> StockBatch:
        return self.ctx.db.execute(
            select(StockBatch)
            .where(StockBatch.tenant_id == self.ctx.tenant_id, StockBatch.id == batch_id)
            .execution_options(populate_existing=True)
        ).scalar_one()

    def balance(self, batch: StockBatch, bin_: Bin) -> StockBalance:
        key = (StockBalance.tenant_id == self.ctx.tenant_id, StockBalance.batch_id == batch.id)
        found = self.ctx.db.execute(
            select(StockBalance)
            .where(*key, StockBalance.bin_id == bin_.id)
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if found is None:
            found = StockBalance(
                tenant_id=self.ctx.tenant_id,
                batch_id=batch.id,
                bin_id=bin_.id,
                warehouse_id=bin_.warehouse_id,
                variant_id=batch.variant_id,
                on_hand=ZERO,
                reserved=ZERO,
            )
            self.ctx.db.add(found)
            self.ctx.db.flush()
        return found

    def _is_open(self, bin_: Bin) -> bool:
        return self.ctx.db.execute(
            select(Bin.is_active & Warehouse.is_active)
            .join(Warehouse, (Warehouse.tenant_id == Bin.tenant_id) & (Warehouse.id == Bin.warehouse_id))
            .where(Bin.tenant_id == self.ctx.tenant_id, Bin.id == bin_.id)
        ).scalar_one()

    # --- Posting ---

    def _ensure_free(self, batch: StockBatch, bin_: Bin, balance: StockBalance, wanted: Decimal) -> None:
        free = balance.on_hand - balance.reserved
        if wanted > free:
            raise Conflict(
                f"Only {free.normalize():f} of batch {batch.number} are free in {bin_.code}",
                code="not_enough_stock",
                extra={"available": str(free), "batch_id": str(batch.id)},
            )

    def _post(
        self,
        batch: StockBatch,
        bin_: Bin | None,
        quantity: Decimal,
        value: Decimal = ZERO,
        expense: Decimal = ZERO,
    ) -> None:
        if bin_ is not None and quantity:
            if quantity > 0 and not self._is_open(bin_):
                raise Conflict(f"{bin_.code} or its warehouse is closed", code="bin_closed")
            balance = self.balance(batch, bin_)
            self._ensure_free(batch, bin_, balance, -quantity)
            balance.on_hand += quantity
        kind, id_, number = self.reference
        self.ctx.db.add(
            StockMovement(
                id=uuid4(),
                tenant_id=self.ctx.tenant_id,
                kind=self.kind,
                variant_id=batch.variant_id,
                batch_id=batch.id,
                warehouse_id=bin_.warehouse_id if bin_ else None,
                bin_id=bin_.id if bin_ else None,
                quantity=quantity,
                value=value,
                expense=expense,
                method=self.method,
                reference_kind=kind,
                reference_id=id_,
                reference_number=number,
                note=self.note,
                created_by=self.ctx.user_id,
            )
        )
        self.ctx.db.flush()

    def receive(
        self, *, variant_id: UUID, number: str, bin_: Bin, quantity: Decimal, value: Decimal,
        cost_status: str,
        received_on: date, receipt_item_id: UUID | None = None, lot: str | None = None,
        expires_on: date | None = None,
    ) -> StockBatch:  # fmt: skip
        fifo = self.method == "fifo"
        batch = StockBatch(
            id=uuid4(),
            tenant_id=self.ctx.tenant_id,
            variant_id=variant_id,
            number=number,
            source="receipt" if receipt_item_id else "opening",
            receipt_item_id=receipt_item_id,
            received_on=received_on,
            lot=lot,
            expires_on=expires_on,
            quantity_in=quantity,
            value_in=value,
            cost_status=cost_status,
            layer_quantity=quantity if fifo else ZERO,
            layer_value=value if fifo else ZERO,
        )
        self.ctx.db.add(batch)
        self.ctx.db.flush()
        item = self.items[variant_id]
        item.quantity, item.value = item.quantity + quantity, item.value + value
        self._post(batch, bin_, quantity, value)
        return batch

    def shift(self, batch: StockBatch, source: Bin | None, target: Bin | None, quantity: Decimal) -> None:
        """Between two places. Without a bin: in transit. Nothing gains or loses value."""
        self._post(batch, source, -quantity)
        self._post(batch, target, quantity)

    def issue(self, batch: StockBatch, source: Bin | None, quantity: Decimal) -> Decimal:
        """Goods leave for good. Their cost follows the costing method, not the batch that was picked."""
        if source is not None:  # Before the cost is worked out, which needs the goods to exist
            self._ensure_free(batch, source, self.balance(batch, source), quantity)
        item = self.items[batch.variant_id]
        if self.method == "fifo":
            layers = list(
                self.ctx.db.execute(
                    select(StockBatch)
                    .where(
                        StockBatch.tenant_id == self.ctx.tenant_id,
                        StockBatch.variant_id == batch.variant_id,
                        StockBatch.layer_quantity > 0,
                    )
                    .order_by(StockBatch.received_on, StockBatch.created_at, StockBatch.id)
                    .execution_options(populate_existing=True)
                ).scalars()
            )
            cost, left = issue("fifo", [Layer(b.layer_quantity, b.layer_value) for b in layers], quantity)
            gone = len(layers) - len(left)
            for b in layers[:gone]:
                b.layer_quantity = b.layer_value = ZERO
            for b, layer in zip(layers[gone:], left, strict=True):
                b.layer_quantity, b.layer_value = layer.quantity, layer.value
        else:
            cost, _ = issue("weighted_average", [Layer(item.quantity, item.value)], quantity)
        item.quantity, item.value = item.quantity - quantity, item.value - cost
        self._post(batch, source, -quantity, -cost, cost)
        return cost

    def found(self, batch: StockBatch, bin_: Bin, quantity: Decimal) -> None:
        """More than the books say. Valued like the stock on hand, or like the batch if there is none."""
        item = self.items[batch.variant_id]
        value, units = (
            (item.value, item.quantity) if item.quantity > 0 else (batch.value_in, batch.quantity_in)
        )
        gain = money(value * quantity / units)
        item.quantity, item.value = item.quantity + quantity, item.value + gain
        if self.method == "fifo":
            batch.layer_quantity, batch.layer_value = (
                batch.layer_quantity + quantity,
                batch.layer_value + gain,
            )
        self._post(batch, bin_, quantity, gain, -gain)

    def take_back(self, batch: StockBatch, bin_: Bin, quantity: Decimal, cost: Decimal) -> None:
        """Sold goods return, at the cost they left with."""
        item = self.items[batch.variant_id]
        item.quantity, item.value = item.quantity + quantity, item.value + cost
        if self.method == "fifo":
            batch.layer_quantity, batch.layer_value = (
                batch.layer_quantity + quantity,
                batch.layer_value + cost,
            )
        self._post(batch, bin_, quantity, cost, -cost)

    def revalue(self, batch: StockBatch, value: Decimal, cost_status: str) -> None:
        """The batch turned out to cost something else. The difference is split by quantity between what
        is left
        and what is gone."""
        difference = value - batch.value_in
        batch.value_in, batch.cost_status = value, cost_status
        if not difference:
            self.ctx.db.flush()
            return
        item = self.items[batch.variant_id]
        fifo = self.method == "fifo"
        # Under weighted average nobody knows whose goods are left. As long as there are enough, all of it
        # stays.
        left = min(batch.layer_quantity if fifo else item.quantity, batch.quantity_in)
        part = money(difference * left / batch.quantity_in)
        part = max(part, -(batch.layer_value if fifo else item.value))
        item.value += part
        if fifo:
            batch.layer_value += part
        self._post(batch, None, ZERO, part, difference - part)

    def unreceive(self, batch: StockBatch) -> None:
        """Take a wrongly entered batch out again. Only while all of it is still here, untouched."""
        item = self.items[batch.variant_id]
        rows = self.ctx.db.execute(
            select(StockBalance, Bin)
            .join(Bin, (Bin.tenant_id == StockBalance.tenant_id) & (Bin.id == StockBalance.bin_id))
            .where(
                StockBalance.tenant_id == self.ctx.tenant_id,
                StockBalance.batch_id == batch.id,
                StockBalance.on_hand > 0,
            )
            .execution_options(populate_existing=True)
        ).all()
        here = sum((b.on_hand for b, _ in rows), ZERO)
        fifo = self.method == "fifo"
        spent = fifo and (batch.layer_quantity, batch.layer_value) != (batch.quantity_in, batch.value_in)
        quantity, value = item.quantity - batch.quantity_in, item.value - batch.value_in
        if here != batch.quantity_in or spent or value < 0 or (quantity == 0 and value != 0):
            raise Conflict(
                "Goods of this receipt were used, sent or counted since. Correct the stock instead",
                code="stock_used",
            )
        if any(b.reserved for b, _ in rows):
            raise Conflict("Some of these goods are reserved. Release them first", code="stock_reserved")
        item.quantity, item.value = quantity, value
        batch.layer_quantity = batch.layer_value = ZERO
        batch.cost_status = "final"
        remaining = batch.value_in
        for i, (balance, bin_) in enumerate(rows):
            part = remaining if i == len(rows) - 1 else money(batch.value_in * balance.on_hand / here)
            remaining -= part
            self._post(batch, bin_, -balance.on_hand, -part)
