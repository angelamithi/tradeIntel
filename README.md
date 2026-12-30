# TradeIntel

Multi-tenant platform for importers and distributors, from field research to the balance sheet.

**Status: Phases 0 to 9 are built. Not live, and not ready for it:** the [checklist](docs/go-live.md) shows what is missing, the [open questions](docs/open-questions.md) who has to decide. What exists: organisations, sign-in with
MFA, roles, branches, audit trail and a platform console; product catalogue, customers, field surveys with offline recording,
review and photos; supplier offers, opportunity ranking, dashboard, and an assistant that runs on a sandbox without an AI model;
purchase requests and orders with approval, payments to suppliers, receipts, shipments, landed cost, samples and documents;
warehouses, stock with its value, reservations, transfers and counts; price lists, quotations, orders, deliveries, invoices, credit notes and customer payments with PDF documents;
double-entry books, expenses, reports, bank statements and suggestions what to buy; plans and limits, support access with leave, requests about personal data,
copies of all records, closing and erasing, monitoring with alerts, and encrypted backups with trial restores; servers with Ansible, signed releases that take themselves back.
**Connections to KRA eTIMS and M-Pesa exist only as sandboxes.** [`PROGRESS.md`](PROGRESS.md) has test results and known gaps.

## Start
```bash
make env install services migrate seed   # PostgreSQL 16, PgBouncer and Redis installed locally
make api      # then, in other terminals: make worker, make beat, make web
```
Open http://localhost:5173. Docker, seeded accounts and mail: [local development](docs/runbooks/local-development.md).

## Find your way
| | |
|---|---|
| [`SPECIFICATION.md`](SPECIFICATION.md) | Requirements |
| [`CLAUDE.md`](CLAUDE.md) | Development rules |
| [`docs/architecture.md`](docs/architecture.md), [`docs/database.md`](docs/database.md), [`docs/adr`](docs/adr/README.md) | Design |
| [`security/threat-model`](security/threat-model/threat-model.md) | Threats, controls, residual risk |
| [`docs/requirements-traceability.md`](docs/requirements-traceability.md) | Requirement to evidence |
| [`docs/go-live.md`](docs/go-live.md), [`docs/acceptance-tests.md`](docs/acceptance-tests.md) | Before launch |
| [`docs/open-questions.md`](docs/open-questions.md) | Decisions of the owner, from all phases |
| [`docs/reviews`](docs/reviews) | Reviews by the author |
| [`docs/backlog.md`](docs/backlog.md) | Plan by phase, decisions needed |
| [`docs/opportunity-scoring.md`](docs/opportunity-scoring.md) | How products are ranked |
| [`docs/landed-cost.md`](docs/landed-cost.md) | How the cost of imported goods is worked out |
| [`docs/stock-costing.md`](docs/stock-costing.md) | FIFO and weighted average |
| [`docs/sales.md`](docs/sales.md) | Prices, orders, invoices, payments, and what is missing for tax |
| [`docs/accounting.md`](docs/accounting.md) | What is posted, months, reports |
| [`docs/replenishment.md`](docs/replenishment.md) | What to buy next |
| [`docs/runbooks`](docs/runbooks) | Procedures: [server](docs/runbooks/server.md), [release](docs/runbooks/release.md), [backup](docs/runbooks/backup-and-restore.md), [monitoring](docs/runbooks/monitoring.md), [incidents](docs/runbooks/incident-response.md), [leaving](docs/runbooks/leaving.md) and more |
| `make help` | Commands |
# tradeIntel
