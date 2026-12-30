# ADR-0028: Controls on money

- Status: Accepted
- Date: 2026-12-29

## Decision
- TradeIntel records money, it never moves any. No payment can be started from here.
- Expenses, refunds to customers and entries by hand need a second person, without exception for owners. The check is in the service and in the database.
- Refunds take only money that is not used for an invoice. Payments never exceed what is owed. Both are checked under a lock.
- Statements are compared with the books and never change them. By itself the software matches only the same reference and amount.
- Recording a payment for something that was approved needs one person, as for suppliers since Phase 4. Reversing it too. See the open question in the backlog.

## Consequences
- An organisation with one person cannot book expenses. It has to invite a second one, for example its accountant.
