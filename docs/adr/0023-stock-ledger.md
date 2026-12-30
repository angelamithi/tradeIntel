# ADR-0023: Stock as a ledger of movements

- Status: Accepted by the implementer. The points marked * should be confirmed by the owner or the accountant
- Date: 2026-12-29

## Decision
- **`stock_movements` is the record** and can only be added to, also by the application's own database role. `stock_balances` (batch and bin) and
  `stock_items` (product) are running totals written in the same transaction. `/stock/reconciliation` adds everything up again and compares.
- **One lock per product.** Every posting locks the `stock_items` rows of its products, in order of their ID, before it reads anything. Postings of the
  same product therefore wait for each other; different products do not. No Redis lock is involved. Check constraints refuse negative and over-reserved stock as well.
- **Goods in transit stay in the ledger**, as movements without a bin. They count in the value but are available nowhere.
- **Batches** record what came in together. People and pickers see batches; the cost follows the costing method, not the batch that was taken ([stock costing](../stock-costing.md)).
- **Value is kept per product for the whole organisation***, not per warehouse. A transfer changes no value.
- **Hold bins** hold goods to be checked. They cannot be reserved or sent. Taking them off hold needs `quality:record`.
- **Picking order**: what expires first, then the oldest. Expired goods are not available.
- **Four eyes*** for everything that changes stock without a receipt: damage, loss, finds, returns to suppliers, opening stock, count differences and goods lost in transit.
  Whoever counted cannot approve the count; whoever sent or received cannot write off. There is no limit below which this is not needed.
- **Counts are blind**: the quantity in the books is hidden until the count is submitted. Each line is compared with the books at the moment it is saved,
  and only the difference is booked, so goods may move during a count.
- **Rights are limited by branch.** Each warehouse belongs to one branch. A role limited to one warehouse means a branch with one warehouse.
- **Receipts** go into stock at once. Before the first warehouse exists they wait and can be booked later. A receipt can be voided only while all of it is untouched.
- Reservations have an end date. The worker frees them the day after.

## Consequences
- One very busy product is a bottleneck. That is the price of never selling twice.
- A one-person organisation cannot enter opening stock, as with orders (ADR-0020).
- Whoever sees all warehouses sees movements of all; the value needs `purchase:read_cost` for the whole organisation.

## Alternatives considered
Locks per batch or bin: more parallel, but the cost calculation needs all batches of a product at once. Balances computed from movements on every read: no
totals to go wrong, but slow. Value per warehouse: possible later, needs a value on every transfer.
