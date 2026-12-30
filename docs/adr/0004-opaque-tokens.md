# ADR-0004: Opaque access tokens in Redis

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
The specification asks for short-lived access tokens, rotating refresh tokens, Redis sessions and immediate revocation.

## Decision
Access tokens are 256-bit random values. Redis stores the session under their SHA-256 hash for 10 minutes. Refresh tokens are single use and hashed in PostgreSQL. Presenting a used one revokes the session. Web clients receive HttpOnly cookies only; native clients receive tokens in the body and must keep them in Keychain or Keystore.

## Consequences
Revocation is immediate and there are no signing keys to manage. Every request needs Redis, and when it is down requests get 503. A client that sends the same refresh token twice in parallel is signed out, so the web client refreshes through a single shared promise.

## Alternatives considered
JWT: no lookup, but revocation needs a denylist in Redis anyway.
