# ADR-0010: Frontend state, API client and UI components

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
The stack is fixed by the specification. Conventions are still needed.

## Decision
Types are generated from OpenAPI and used with `openapi-fetch`. TanStack Query keys start with user and tenant ID, and the cache is cleared on logout and tenant switch. Zustand holds only UI state. shadcn/ui components are kept in the repository. The service worker precaches static assets only and never API responses.

## Consequences
CI fails if the generated client is stale. Hiding a button is a convenience; the server decides.

## Alternatives considered
Handwritten client types: they drift.
