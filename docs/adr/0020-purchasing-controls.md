# ADR-0020: Controls in purchasing

- Status: Accepted by the implementer, the owner should confirm the points marked with *
- Date: 2026-12-28

## Decision
- **Four eyes.** Nobody approves a request or order they prepared or changed since the last approval, including the owner*. An approval names the version that was seen.
- **An approved order is never edited.** An amendment keeps a snapshot, raises the revision and needs a new approval. Until then nothing can be paid or received.
- **Numbers without gaps**, per organisation, kind and year, from a locked counter in the same transaction. Creating orders is therefore serial within one organisation.
- **Payments** are only added. A mistake is corrected by a reversal. A payment above what the order costs is refused, counted under a row lock.
  Recording a payment moves no money. An `Idempotency-Key` is required.
- **Receiving** more than ordered needs the right `purchase:over_receive` and a reason*. People who only receive see no prices.
- **Lock order**: shipment first, then orders by ID. Every operation that touches both keeps to it.
- There are no approval limits by amount*.

## Consequences
**An organisation with one person cannot approve anything.** It needs a second member with the right. An exception would remove the control for everyone,
so none was built. Two people who work together can still defeat it; the audit trail shows both.
