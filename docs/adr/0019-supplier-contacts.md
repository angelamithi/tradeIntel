# ADR-0019: People at suppliers

- Status: Accepted by the implementer, needs the same legal review as ADR-0015
- Date: 2026-12-28

## Context
Section 7.5 asks for supplier contacts. They are personal data of people who often live outside Kenya.

## Decision
- At most three per supplier: name or role, email and phone. No free text.
- Only people with `supplier:manage` see them. They are not part of the supplier's own response, of orders or of what the assistant can read.
- Deleted automatically after the same period as customer contacts (default 24 months) without an order, an offer or a change.
- The audit trail records that contacts changed, not what they were.

## Consequences
Auditors and accountants do not see whom to call. Give them the right, or ask procurement.
