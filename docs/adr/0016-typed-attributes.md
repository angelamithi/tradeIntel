# ADR-0016: Product attributes as validated JSON

- Status: Accepted for Phase 2, subject to phase-gate review
- Date: 2026-12-28

## Context
The specification lists an `attribute_values` table. Attributes differ per category and are always read and written together with their variant.

## Decision
Definitions are rows in `attribute_definitions`. Values are a JSONB object on the variant, checked by the service against the definitions.

## Consequences
One row per variant and no joins. The database itself does not check the values. If filtering by attribute becomes important in Phase 3, a GIN index can be added.

## Alternatives considered
A row per value: checked by the database, but many joins and a column per data type.
