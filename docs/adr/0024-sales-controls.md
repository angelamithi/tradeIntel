# ADR-0024: Controls in sales

- Status: Accepted by the implementer. The points marked * should be confirmed by the owner
- Date: 2026-12-29

## Decision
- **One lock per customer.** Everything that changes an order, delivery, invoice or payment locks the customer first, then the document, then the stock. So a credit limit,
  a deposit or a quantity cannot be used twice, and the order of locks is always the same (`sales/common.py`).
- **Nothing is counted twice, because progress is not stored.** What is reserved, sent, returned, invoiced and credited of an order line is added up from the documents each time (`common.progress`).
- **Approval only for what is unusual***: special prices, credit limit, overdue invoices, stopped customers. The person who wrote or changed the order cannot approve it, also as an owner.
  The reasons are worked out again at the moment of approval.
- **No credit means payment before delivery***, checked when goods leave, not when they are ordered.
- **Orders reserve batches and bins** in `sales_allocations`, next to the reservations of Phase 5. While goods are picked, the lines of the delivery hold them. The check of the stock books covers all three.
- **Who sees which customer decides who sees the documents.** `sale:read` alone shows nothing. The warehouse sees deliveries of its branch, without prices. Costs and margins need the right to see the value of stock.
- **Set by different people***: salespeople cannot set prices, limits or tax. The accountant can.
- **Customers recorded twice** can be merged only while the one that goes has no sales documents, because those are not rewritten.

## Consequences
- Two people working on the same customer wait for each other for a moment. Different customers do not.
- An organisation with one person cannot approve its own special prices or credit notes, as with purchases (ADR-0020).
- Accountants now need a second factor to sign in, because they can change bank details on invoices and approve credit notes.

## Alternatives considered
Running totals on the order: faster lists, but one more thing that can go wrong. Locks per order: two orders of one customer could pass the limit together.
