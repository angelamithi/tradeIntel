# ADR-0017: Deterministic scoring with visible gaps

- Status: Accepted, thresholds to be reviewed by the owner
- Date: 2026-12-28

## Context
The specification fixes seven parts and their weights, asks for documented normalisation, and forbids inventing missing inputs.

## Decision
Pure functions on `Decimal` in `scoring.py`, with a `FORMULA_VERSION`. Weights and assumptions are rows that are never updated; each change is a new version. An unknown part counts as zero, and the possible range is shown beside the score. A saved list stores all inputs and results as JSON and cannot be changed. Details: [How opportunities are scored](../opportunity-scoring.md).

## Consequences
The same inputs always give the same ranking, and an old list can be explained. The ranking is computed on request: about 1 s for 150,000 observations. The dashboard keeps a slow result for one minute. Beyond that, a summary table maintained by the worker would be the next step.

## Alternatives considered
Re-spreading the weights over the known parts: rewards products about which little is known. Average values for unknown parts: invents data. Letting a model score: not repeatable, and forbidden by section 8.
