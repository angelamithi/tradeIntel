# ADR-0003: Forced RLS with one database role per trust plane

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
Tenant isolation is the most important security property. Application filters alone fail with one missed clause. Login must find users before a tenant is known, and platform staff must not read tenant data.

## Decision
RLS is enabled and forced on every tenant table. Four runtime roles (`ti_auth`, `ti_app`, `ti_platform`, `ti_worker`) have separate grants and policies, and `ti_owner` runs migrations. Context is transaction-local. Composite foreign keys back this up structurally. `ti_platform` may insert the initial rows for a tenant only in the transaction that created it, which the policy checks by comparing `tenants.created_at` with `transaction_timestamp()`.

## Consequences
A bug in business code cannot read password hashes or another tenant. The API keeps three connection pools. Every new table needs explicit grants and policies, and a catalogue test enforces this. RLS does not contain an attacker who can run arbitrary SQL as `ti_app`, because they could set the context themselves.

## Alternatives considered
Schema or database per tenant: strong separation, but migrations and pooling become hard at 1,000+ tenants. Single role with RLS: login would need a bypass.
