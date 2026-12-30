# System architecture

Status: Phases 0 to 3 are implemented. Later phases are design only and are marked as such.
Source of requirements: [`SPECIFICATION.md`](../SPECIFICATION.md).

## 1. Context

```mermaid
flowchart LR
  subgraph People
    M[Field marketer]:::p
    O[Tenant staff]:::p
    A[Platform administrator]:::p
  end
  subgraph TradeIntel
    W[Web / PWA<br/>React + Vite]
    N[Native shell<br/>Capacitor - Phase 2]
    API[FastAPI]
    WK[Celery workers]
  end
  M --> N & W
  O --> W
  A --> W
  W & N --> API
  API --> WK
  WK --> MAIL[SMTP provider]
  AIW[AI worker] -. off until contracted .-> GEM[Gemini API]
  API --> AIW
  WK -. Phase 7 .-> ETIMS[KRA eTIMS]
  WK -. Phase 7 .-> PAY[Payment providers]
  classDef p fill:#e6f4f3,stroke:#0f766e
```

## 2. Runtime containers

```mermaid
flowchart TB
  B[Browser] -->|TLS| NG[Nginx<br/>static SPA + reverse proxy]
  NG -->|/api| API1[API replica 1..n]
  API1 -->|ti_auth / ti_app / ti_platform| PGB[PgBouncer<br/>transaction pooling]
  WK[Celery worker 1..n] -->|ti_worker / ti_app / ti_auth| PGB
  AIW[AI worker<br/>queue ai, holds the provider key] -->|ti_app| PGB
  BEAT[Celery beat<br/>single instance] --> RS
  PGB --> PG[(PostgreSQL 16<br/>authoritative)]
  SLOW[Slow worker<br/>copies of all records] -->|ti_app| PGB
  API1 --> RS[(redis-state<br/>sessions, throttles, queue<br/>noeviction + AOF)]
  WK --> RS
  API1 --> RC[(redis-cache<br/>disposable, allkeys-lru)]
  MIG[migrate job<br/>ti_owner] --> PG
  BK[backup<br/>pgBackRest] --> PG
  BK --> REPO[(encrypted repository)]
  PROM[Prometheus, Loki, Tempo<br/>Grafana, Alertmanager] -.->|private network| API1
```

API processes hold no session, permission or rate-limit state in memory, so replicas can be added behind Nginx
without sticky sessions. PostgreSQL is the only source of truth for business records.

## 3. Trust planes

The backend is divided into planes. Each has its own PostgreSQL login role, so a defect in one plane is contained by
database grants as well as by application code ([ADR-0003](adr/0003-database-roles-and-rls.md)).

| Plane | Routes | DB role | Can reach | Cannot reach |
|---|---|---|---|---|
| Identity | `/auth/*` | `ti_auth` | credentials, sessions, MFA, invitation acceptance | tenant business tables, platform tables |
| Tenant | everything tenant-scoped | `ti_app` | rows of the one tenant in transaction context | password hashes, MFA secrets, sessions, other tenants |
| Platform | `/platform/*` | `ti_platform` | tenant metadata, subscription, usage counters | memberships, branches, audit trail, any business row |
| Worker relay | none | `ti_worker` | outbox envelopes only | everything else; handlers re-enter a plane above |
| Migration | none | `ti_owner` | DDL | not used at runtime |

None of these roles is a superuser, none has `BYPASSRLS`, and the four runtime roles own no objects.

## 4. Request lifecycle (tenant plane)

```mermaid
sequenceDiagram
  participant C as Client
  participant API
  participant R as redis-state
  participant DB as PostgreSQL (ti_app)
  C->>API: request + session cookie + CSRF token
  API->>R: look up SHA-256(access token)
  alt Redis unavailable
    API-->>C: 503 (fails closed)
  end
  API->>API: origin and CSRF check for unsafe methods
  API->>DB: BEGIN, set_config(tenant_id, user_id, local)
  API->>DB: tenant status + membership status + authz_version
  API->>API: effective permissions (cache keyed by authz_version)
  API->>API: MFA gate, then required permission
  API->>DB: service work, audit row, outbox row
  API->>DB: COMMIT
  API-->>C: response
  Note over API,DB: A denial rolls back, then is audited in a separate transaction
```

The tenant ID always comes from the server-side session. No tenant endpoint accepts one from the client. The only
client-supplied tenant ID is on `POST /auth/switch-tenant`, which checks for an active membership first.

## 5. Module layout

`backend/app/domains/<domain>/` contains `models`, `schemas`, `service`, `routes`. Routes parse and authorise, services
hold rules and never commit, and the unit of work commits once per request. A domain may call another domain's
service but must not import its models for writes. `core/` never imports from `domains/`.

## 6. Asynchronous work

Services write an `outbox_events` row in the same transaction as the business change. The relay claims rows with
`FOR UPDATE SKIP LOCKED` and handles each in its proper plane. Delivery is at least once, so handlers must be
idempotent. Payloads contain identifiers only, never tokens or personal data ([ADR-0008](adr/0008-transactional-outbox.md)).

## 7. Field research

```mermaid
sequenceDiagram
  participant F as Survey form
  participant S as Device store (encrypted)
  participant Y as Sync
  participant API
  participant DB as PostgreSQL
  F->>S: save every change
  F->>S: finish (status ready)
  Note over Y: on reconnect, every minute, or by button
  Y->>API: POST /surveys/submit (ID, revision, person, tenant)
  API->>DB: advisory lock on the ID
  alt already received
    API-->>Y: same answer, accepted_now = false
  else new
    API->>DB: check membership, permission, customer
    API->>DB: survey, normalised prices, flags, audit
    API-->>Y: accepted
  end
  Y->>API: PUT photo (ID), repeated until confirmed
  API->>API: decode and re-encode
  Y->>S: delete the draft
```

A lost connection, a busy server or lost access keeps the draft and stops. Any other refusal marks the draft for a person
to look at. Photos are in PostgreSQL ([ADR-0013](adr/0013-photos-in-postgresql.md)); offline storage is described in
[ADR-0014](adr/0014-offline-drafts.md).

## 8. AI gateway

```mermaid
sequenceDiagram
  participant U as Person
  participant API
  participant W as AI worker
  participant M as Model (assumed hostile)
  participant T as Tool layer
  participant DB as PostgreSQL (ti_app, as the person)
  U->>API: question
  API->>DB: switches, permission, set aside budget, store redacted question, outbox
  W->>DB: claim once
  loop at most 6 rounds
    W->>DB: rights and switches as they are now
    W->>M: rules, question, facts by reference, permitted tools
    M-->>W: tool call or answer
    W->>T: check list, arguments, rights
    T->>DB: domain service, read only
    T-->>W: facts F1, F2, P1
  end
  W->>W: withhold sentences with own numbers, addresses, unknown references
  W->>DB: answer, trace, give back unused budget
  U->>API: poll, sees text with figures filled in from the records
```

No database connection is held while waiting for the model. Reasons and open decisions: [ADR-0018](adr/0018-ai-gateway.md).

## 9. From order to landed cost

```mermaid
flowchart LR
  R[Request] -->|somebody else approves| O[Order draft]
  O -->|submit, somebody else approves| A[Approved order]
  A -->|amend: new revision| O
  A --> P[Payments, reversals]
  A --> S[Shipment: goods of one or more orders]
  S --> C[Costs: estimates, then real]
  A --> G[Receipt: accepted, refused]
  S --> G
  C --> L[Landed cost submitted, all locked]
  G --> L
  L -->|somebody else approves| V[Approved version]
  V -->|reopen: adjustment| C
```
Status is worked out from milestones and receipts, not set by hand. Operations that touch a shipment and orders lock the shipment first, then the orders by ID.
Reasons: [ADR-0020](adr/0020-purchasing-controls.md), [ADR-0021](adr/0021-landed-cost.md). Files: [ADR-0022](adr/0022-documents.md).

## 10. Stock

```mermaid
flowchart LR
  G[Receipt] --> L[(Ledger)]
  O[Opening stock, finds, losses] -->|somebody else approves| L
  C[Blind count] -->|somebody who did not count approves| L
  T[Transfer: sent, in transit, received] --> L
  V[Approved landed cost] -->|new value| L
  L --> B[Balances by batch and bin]
  L --> I[Quantity and value by product]
  R[Reservations] --> B
```
All of it goes through `inventory/ledger.py`. Lock order: shipment, orders, the document itself, then the stock items by product ID.
Reasons: [ADR-0023](adr/0023-stock-ledger.md).

## 11. Sales
```mermaid
flowchart LR
  Q[Quotation] --> O[Order]
  O -->|"unusual price, credit"| A[Second person]
  A --> C[Confirmed, goods reserved]
  O --> C
  C --> P[Picking, packed]
  P -->|"paid or on credit"| D[Sent off: Ledger.issue]
  D --> I[Invoice, fixed]
  D --> R[Return: Ledger.take_back]
  R --> N[Credit note, second person]
  I --> N
  M[Payment] --> I
```
`domains/sales`: `pricing.py` holds the arithmetic, `settings.py` prices, taxes and terms, `orders.py`, `deliveries.py` and `billing.py` the steps, `common.py` the locks and the progress
of each line, `views.py` what is shown to whom, `pdf.py` the papers. For users: [`docs/sales.md`](sales.md).

## 12. Platform, leaving and operations
```mermaid
flowchart LR
  A[Platform administrator] -->|asks: areas, hours, reason| S[Support request]
  S -->|owner allows| L[Looks: GET only, each page recorded]
  O[Owner] --> E[Copy of all records]
  O --> C[Asks to close] -->|30 days| X[Closed] -->|90 days, no hold| D[Erased by an operator]
```
Parts that a plan leaves out are removed from the permissions in `authz.resolve`. `domains/platform` has plans, charges, support and health, `domains/leaving` copy, closing and erasing,
`domains/privacy` requests, notices and retention, `core/telemetry.py` metrics and traces. Reasons: ADR-0030 to 0035.

## 13. Scaling path

1. One VM on Docker Compose. **This is not highly available.**
2. More API and worker replicas; dedicated database VM.
3. Load balancer, PostgreSQL streaming replica, Redis with replicas.
4. Orchestration only if measured load justifies it.

Posting to the books visits every organisation once a minute, one after the other: 3 to 5 seconds for 1,000 organisations without news. Later this has to be split into one task each.

Capacity figures in the specification are objectives, not results. [What was measured](runbooks/load-testing.md#results).

## 14. From the source to the server
```mermaid
flowchart LR
  M[main, CI green] --> B[Build, scan, sign] --> R[release.txt: five digests]
  R -->|key that starts one program| S[Staging: ti-release]
  S --> T[Pages, ZAP, speed]
  T -->|a person approves| P[Production: ti-release]
  subgraph ti-release
    V[Signatures] --> K[Backup] --> G[Migration] --> U[Start] --> L[Look from outside]
    L -->|fails| Z[Release before]
  end
```
Servers come from `infrastructure/ansible`, releases from `infrastructure/deploy`. Reasons: [ADR-0036](adr/0036-releases.md).

## 15. Planned components (not built)

| Component | Phase | Design constraint fixed now |
|---|---|---|
| Native projects | after 9 | Projects and a workflow exist; the app was never built. See `runbooks/native-app.md` |
| Real tax and payment providers | after 9 | One adapter each behind `app/integrations`, fixed hosts. See `runbooks/connections.md` |
| Check from outside, second backup repository | 9 | Both need a service chosen by the owner |
