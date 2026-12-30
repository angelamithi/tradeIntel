# ADR-0005: Permission model, default roles and delegation

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
Tenants need custom roles, optional scopes and protection against self-escalation.

## Decision
Permissions are `resource:action` rows. Default roles exist in every tenant, but their permission sets live in one global table, so a later migration can extend them for all tenants at once. Custom roles store their own set. Assignments are tenant-wide or limited to a branch. An actor may only create, edit, assign or remove what is within their own effective permissions, and may not alter their own access.

## Consequences
Default roles are immutable; tenants copy them to customise. Scopes for warehouse, assigned customer and own records arrive with those tables. Only permissions that an endpoint enforces are in the catalogue, so field and warehouse roles have few rights until their phases land.

## Alternatives considered
External policy engine: more moving parts than the current rules need.
