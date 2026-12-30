# ADR-0007: Each organisation chooses FIFO or weighted average

- Status: Accepted. The owner asked for both on 2026-12-29. **An accountant still has to review the details below**
- Date: 2026-12-28, changed 2026-12-29 (before: FIFO only, proposed)

## Decision
- `tenants.stock_costing` is `fifo` (default) or `weighted_average`, set under Settings by whoever may change the organisation. Changes are audited.
- One method for the whole organisation, not per product or warehouse.
- Weighted average is the **moving** average: worked out again with every delivery, not once a month.
- The calculation is a pure function, `backend/app/domains/inventory/valuation.py`, explained in [stock costing](../stock-costing.md).
- LIFO is not offered. International standards (IAS 2) do not allow it.

## In use since Phase 5
- The method is written on every movement.
- **Assumption 1:** it cannot be changed once there is stock. A change of accounting policy would need a procedure that an accountant defines.
- **Assumption 2:** late landed costs are split by quantity between the stock and the goods that left, see [stock costing](../stock-costing.md).

## Alternatives considered
FIFO only: simpler, but not what every firm uses. Average per month: common, but gives no margin until the month is closed.
