# ADR-0027: The books follow from the records

- Status: Accepted. **Accounting policy not reviewed by an accountant**
- Date: 2026-12-29

## Context
Entries could be written in the same transaction as each sale or receipt, or derived afterwards.

## Decision
- **Derived afterwards**, by one module that reads all others and is read by none. Selling and receiving do not wait for the books, cannot fail because of them, and an organisation can start its books at any time with its whole history.
- One entry per record, enforced by a unique key on kind and record. Mapping in [`accounting.md`](../accounting.md).
- PostgreSQL enforces what must never be wrong: a deferred constraint trigger for equal debit and credit, a trigger for closed months, only `SELECT` and `INSERT` on the journal, and a second person for each decision.
- Reports are sums over journal lines. A separate check adds up the records again and compares.

## Consequences
- The books are up to a minute behind. The page says until when they are complete.
- A new kind of record or stock movement needs an entry in `posting.py`. The test with random mixtures fails otherwise.
- Changing the mapping does not change old entries. It would need correcting entries.
