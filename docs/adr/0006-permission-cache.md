# ADR-0006: Permission cache keyed by version

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
The specification asks for Redis permission caching with invalidation. A missed invalidation would leave revoked access working.

## Decision
Each request reads tenant status, membership status and `tenants.authz_version` from PostgreSQL in one indexed query. Role changes increment the version in the same transaction. The permission set is cached under a key containing that version.

## Consequences
Nothing has to be invalidated: after a commit, the old key is never read again. If the cache is lost, permissions come from the database. The cost is one small query per request.

## Alternatives considered
Deleting keys after commit: a crash in between leaves stale rights until the TTL.
