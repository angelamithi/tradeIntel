# ADR-0011: Docker Compose on Angani first

- Status: Accepted for Phase 0 and 1, subject to phase-gate review
- Date: 2026-12-28

## Context
The specification calls for Compose on a Linux VM at Angani, with later scaling.

## Decision
Immutable images deployed by digest with Compose. Ansible configures the host. No provider-specific service is assumed until Angani's offering is verified.

## Consequences
One VM is a single point of failure, so 99.9% availability is not achievable at this stage. RPO and RTO targets need WAL archiving and restore drills, planned for Phase 8.

## Alternatives considered
Kubernetes: not justified by current load.
