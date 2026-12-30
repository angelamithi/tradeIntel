# ADR-0002: Synchronous SQLAlchemy sessions

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
The same services run in the API and in Celery. Celery tasks are synchronous, and Argon2 and PDF generation are CPU bound.

## Decision
Use synchronous SQLAlchemy 2 with psycopg 3. FastAPI runs `def` endpoints in its thread pool. Scale with processes and replicas.

## Consequences
One service layer and no accidental event-loop blocking. Concurrency per process is bounded by the thread pool and database pool. Long AI calls in Phase 3 must run in workers, not request threads.

## Alternatives considered
Async SQLAlchemy: better idle concurrency, but needs a second code path or an event loop inside Celery.
