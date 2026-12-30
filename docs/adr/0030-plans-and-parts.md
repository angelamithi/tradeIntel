# ADR-0030: Plans, limits and parts that can be left out

- Status: Accepted
- Date: 2026-12-29

## Decision
- A plan is a template. Giving it to an organisation copies its limits: seats, file storage, tokens of the assistant, and parts left out. A later change of the plan does not reach back.
- Parts are `sales`, `finance`, `assistant` and `connections`. Leaving one out removes its permissions from everybody there, in one place (`authz.resolve`). No screen or service has a check of its own.
- Nothing is deleted when a part is left out. Records come back with it. The journal goes on being posted in the background.
- Plans ship without a price. Charges are entered and marked as paid by hand, with numbers in sequence. A payment provider would be an adapter in `app/integrations`.
- Late payment stops nothing by itself. A person suspends an organisation.

## Consequences
- A new permission belongs to a part through its first word. `test_a_part_that_is_off_is_gone_for_everyone_at_once` shows how it works.
- Limits hold for new use. Nobody is removed when seats are reduced, and no file is deleted.
