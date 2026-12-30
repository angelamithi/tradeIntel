# ADR-0012: Tenants are provisioned by the platform

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
The specification forbids public self-assignment of tenants and roles.

## Decision
A platform administrator creates a tenant with an owner email. In one transaction this creates the tenant, subscription, default roles and an owner invitation. The first platform administrator is created by a CLI that uses the migration role.

## Consequences
There is no public signup. A trial signup flow would need a new decision, with abuse controls.

## Alternatives considered
Open signup: more growth, but more abuse surface before billing exists.
