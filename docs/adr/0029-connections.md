# ADR-0029: Connections to outside services

- Status: Accepted
- Date: 2026-12-29

## Decision
- Adapters behind small interfaces in `app/integrations`. A provider is a fixed name in the code with a fixed host, never an address that a user enters.
- Built today: sandboxes only. They are labelled everywhere, refused in production, and never fill a tax reference.
- Outgoing: queued with the document in the same transaction, sent by the worker with no transaction open, answers stored as a short code or reference. What a provider writes is not stored as it is.
- Incoming: a public address per connection. HMAC-SHA256 over time and raw body, five minutes, uniform refusal, rate limit, one row per transaction. Work happens later in the worker with the current rights of the person who made the connection.
- Secrets are made by us, shown once and stored encrypted.

## Consequences
- No real provider can be connected by changing a setting. Each needs code, tests against its own test environment, and the owner's approval. Steps: [runbook](../runbooks/connections.md).
- M-Pesa does not fit the incoming scheme, because it does not sign. Its adapter needs a query back to Safaricom.
