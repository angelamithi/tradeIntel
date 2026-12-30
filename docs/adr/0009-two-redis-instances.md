# ADR-0009: Separate Redis for state and cache

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
A cache needs eviction. Sessions and queues must never be evicted.

## Decision
`redis-state` uses `noeviction` with AOF for sessions, throttles and the Celery broker. `redis-cache` uses `allkeys-lru` without persistence.

## Consequences
Two small containers. Losing the cache is harmless. Losing state signs users out but loses no business data.

## Alternatives considered
One instance with database numbers: eviction policy and memory are shared.
