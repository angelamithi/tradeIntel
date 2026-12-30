# TradeIntel: rules for development

Multi-tenant SaaS for importers and distributors. `SPECIFICATION.md` is authoritative. Read `PROGRESS.md` first to
see what exists, then the ADRs that touch your change.

## Do not
- Change the stack in section 3 of the specification without the owner's agreement and a new ADR.
- Deploy, spend money, use live credentials or touch production without explicit approval.
- Invent tax rates, supplier prices, credentials or live integrations. Use a sandbox adapter with a clear label.
- Say something works, is secure or is production-ready unless you ran the check. Record real results in `PROGRESS.md`.
- Start the next phase before the owner has reviewed the current one.
- Present placeholders as finished features. Leave unfinished pages out of the navigation.

## Tenant isolation (never relax)
1. New tenant table: `tenant_id uuid NOT NULL`, RLS enabled **and forced**, a `tenant_isolation` policy with `USING`
   and `WITH CHECK`, `UNIQUE (tenant_id, id)`, composite foreign keys to other tenant tables, and explicit grants.
   `test_schema_invariants.py` fails otherwise.
2. The tenant comes from the session, never from the request.
3. Use `uow(plane, tenant_id=..., user_id=...)`. No other code opens sessions. Context is always transaction-local.
4. Still filter by `tenant_id` in queries. RLS is the second barrier, not the only one.
5. A foreign ID answers exactly like a missing one: 404.
6. Cache keys start with `tenant:{id}:user:{id}`. Workers take IDs, set context and recheck tenant status.
7. Add a cross-tenant test for each new endpoint, export, job, file path and AI tool.

## Authorisation
- Every route uses `require("resource:action")` (several mean any of them, and the service must narrow the rows), `PlatformDep` or `PrincipalDep`. Public routes are listed in
  `test_route_guards.py`.
- New permission: add it to `security/permissions.py`, bump `CATALOG_VERSION`, add a migration for the catalogue and
  the default roles. Only add permissions that an endpoint enforces.
- Anything that changes access calls `ctx.lock_access()` first.
- Marketers must not see supplier costs or margins. Use a separate `read_cost` permission and leave the field out.

## Backend
- Synchronous SQLAlchemy (ADR-0002). Services do not commit. Routes authorise, services hold the rules.
- Dependencies that own a transaction use `scope="function"`, so that the commit happens before the response.
- State changes are commands (`POST /x/{id}/approve`), not status patches.
- Money and quantity: `Decimal` and `NUMERIC`, currency and unit stored beside them, explicit rounding. Never float.
- Posted financial and stock records are immutable. Correct them with a reversal.
- PostgreSQL row locks protect stock and money. Redis locks never do.
- Side effects go through `outbox.publish` with IDs only. Handlers are repeatable.
- Creating endpoints accept `Idempotency-Key`; for financial ones it is required.
- Audit every mutation in the same transaction, without secrets or needless personal data.
- Migrations: expand, then contract. Never edit one that has been released.

## Frontend
- Server state in TanStack Query with `useScope()` keys. Zustand for interface state only.
- No tokens or business data in web storage. The service worker caches static files only.
- Never `dangerouslySetInnerHTML`. Hiding a control is a convenience; the server decides.
- After an API change run `make openapi`.
- Text is plain and in sentence case. Every page handles loading, error and empty states, works at 360 px and passes axe.

## Field research (Phase 2)
- A submission is identified by device-chosen ID and revision. Keep every endpoint used by sync safe to repeat.
- Recorded prices are never updated. Corrections add rows and mark the old ones as superseded.
- Normalised figures are stored with the pack size and rate that were used. A missing rate stays missing.
- Flags are hints for people. Never reject or approve because of one.
- `/field-data` and device storage must not gain contacts, locations or anything not needed to fill in a survey.
- New personal data needs a purpose, a retention rule in `privacy/service.py`, and a row in the processing inventory.
- Uploaded images go through `research/images.py`. Never store or serve an original.
- Sync logic is tested on both stores in `frontend/tests/offline.test.ts`. A new store method needs both.

## Opportunities (Phase 3)
- A change to a rule or constant in `scoring.py` needs a new `FORMULA_VERSION`, `docs/opportunity-scoring.md` and hand-worked tests.
- Unknown stays unknown: no default prices, costs, tax rates or demand. Show what is missing.
- Offers, assumptions and saved lists are never updated. Survey demand is always labelled as an estimate.

## AI (Phase 3)
- Assume that the model is controlled by whatever it reads. A prompt is never a control. Read ADR-0018 first.
- A tool reads through a domain service as the requesting person, has typed bounded arguments and takes no tenant or record ID.
  Add it to `test_agents_have_only_reading_tools` and add hostile cases to `security/ai-evals`.
- Hand out figures with `Workbook.add`, so that they get a reference and a source. Names of people and businesses: `hidden=True`.
- A change to the prompt or a tool description needs a new `PROMPT_VERSION`.
- No database transaction stays open during a provider call. Only `ai/provider.py` talks to a provider, to one fixed host.
- Never connect a real provider or key without the owner's approval.

## Purchasing and imports (Phase 4)
- Lock the shipment first, then its orders by ID. Read totals only after locking.
- Whoever prepared something never approves it. No exception for owners. Approvals name the version that was seen.
- Payments, costs, receipts, rates and landed costs are only added, voided or reversed. Approved orders change by amendment only.
- A change to `imports/costing.py` needs a new `FORMULA_VERSION`, `docs/landed-cost.md` and hand-worked tests.
- Never ship or suggest a duty or tax rate. Missing codes and rates are shown, never taken as zero.
- Prices need `purchase:read_cost`. Leave them out of the answer for everyone else.
- A PDF stays closed until `check_document` has run. Never parse one inside the API or show one inside the page.

## Stock (Phase 5)
- Only `inventory/ledger.py` changes stock. A `Ledger` locks its products; lock every other document before creating it.
- `stock_movements` is only added to. After any change here run `test_books_balance_after_any_mixture_of_steps`.
- Goods leave without a sale only with a second person. Counting stays blind.
- Every query on stock is limited with `service.visible` or `warehouse_ids`. Value only through `reports.sees_value`.
- `reserved` is changed only by `inventory.service` and by a dispatch. A new kind of reservation has to be added to `reports.reconcile`.

## Sales (Phase 6)
- Lock with `lock_order` or `lock_customer` before reading totals. Order: customer, document, number, `Ledger`.
- What was sent, invoiced or credited comes from `common.progress`. Never store such a total.
- Invoices, lines and payments are never updated, except the columns granted in migration 0015. Correct with a credit note or a reversal.
- Never ship, guess or default a tax rate. Never call a document a tax invoice before eTIMS answers for it.
- Every query on sales goes through `customers.visible` or `deliveries.visible`. Costs and margins only with `reports.sees_value`.
- Text in a PDF goes through `_p`. Never build a `Paragraph` from raw text.
- A change to `pricing.py` needs `docs/sales.md` and hand-worked tests.

## Finance and connections (Phase 7)
- Entries come only from `accounting/posting.py`. Never write a journal line in a sale or receipt. A new kind of record or movement needs a source there, a row in `docs/accounting.md` and a hand-worked test.
- After any change to money, stock or orders run `test_the_books_agree_with_the_records_after_anything`.
- Lock customer, expense or shipment first, `lock_settings` last.
- Expenses, refunds and entries by hand are never approved by their author. No exception for owners.
- A statement never changes the books. Only the same reference and amount are matched without a person.
- Providers live in `app/integrations` with fixed hosts. No sandbox in production, and no sandbox answer in `fiscal_reference`. Never connect a real provider without the owner's approval.
- A message from outside is believed only after proof of its origin, and recorded with the current rights of the person who made the connection.
- `inventory/replenishment.py` suggests, people decide. A change needs `docs/replenishment.md` and hand-worked tests.

## Platform, privacy and operations (Phase 8)
- A new tenant table also needs `CREATE POLICY erase` for `ti_owner` (as in migration 0019) and is part of the copy of all records, or has a reason in `leaving/export.LEFT_OUT`. A column with a secret goes into `SECRETS`.
- The platform never reads tenant content. Support access stays read-only: a route with files, exports or personal details goes into `_NOT_FOR_SUPPORT` or hides them when `ctx.support`.
- What the platform does to an organisation is recorded with `audit_both`.
- No name, address, ID or value in metrics, traces or logs. New labels must have few values.
- A job that must not stop silently calls `health.beat`, gets a limit in `EXPECTED`, an alert with a test, and a section in a runbook.
- A new Redis key needs a pattern in `infrastructure/docker/redis/config.sh`.
- Only `cli erase-tenant` deletes an organisation. Never give a runtime role such rights.

## Releases and servers (Phase 9)
- A migration only adds. What is no longer used goes one release later, because the program before has to run on the newer database.
- `ti-release` accepts digests of signed images and nothing else. Never give the deployment key another command, and never add an argument that comes from outside.
- Changes to compose files, `ti-release` or `backup.sh`: run `make test-release` and `make test-backup`. Both do it for real.
- `set -e` does not count inside a condition. Functions called in one say `|| return 1`.
- A new service needs an image in the release or a pinned one, a limit for memory, and a place in `compose.server.yaml`.
- Load and ZAP never against production. A finding is accepted only with a reason in the review.
- Nothing goes to production without the owner's approval for that release.

## Commands
`make help` lists everything. Before finishing: `make check`, `make e2e` for interface changes, `make scan`.
Tests need real PostgreSQL, PgBouncer and Redis (`make services`). Do not mock the database.

## Definition of done for a phase
Migrations, API, interface, permissions, tests (including negative ones), docs, threat model, traceability matrix and
`PROGRESS.md` updated with actual results. Then stop for review.
