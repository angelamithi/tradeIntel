# ADR-0001: Modular monolith with domain modules

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
The system covers about nine business domains that share transactions (receipt, stock, ledger). The team is small and the first host is a single VM.

## Decision
One FastAPI deployable plus Celery workers from the same image. Code is split under `app/domains`. Routes authorise, services hold rules, and one unit of work commits per request.

## Consequences
Cross-domain invariants stay in one database transaction. Module boundaries rely on review and import rules rather than a network. A domain can be extracted later because side effects already go through the outbox.

## Alternatives considered
Microservices: distributed transactions for stock and money, with no scaling need shown.
