# Requirements traceability matrix

Status: **Verified** = implemented and covered by the named check, which was run. **Partial** = the gap is stated.
**Planned** = not started. Test files are in `backend/tests/integration/` unless a path is given.

| Spec | Requirement | Phase | Status | Implementation | Evidence or gap |
|---|---|---|---|---|---|
| 4 | Repository layout, domain modules, generated client | 0 | Verified | `backend/app/domains`, `frontend/src` | CI drift checks; `ansible/` and `monitoring/` are added in their phases |
| 4 | Transactional outbox | 1 | Verified | `core/outbox.py`, `workers/outbox.py` | `test_outbox.py`, `test_concurrency.py` |
| 5 | Users in several tenants; explicit switch | 1 | Verified | `/auth/switch-tenant` | `test_isolation_api.py`, `e2e/isolation.spec.ts` |
| 5 | Owner invites users | 1 | Verified | `/invitations` | `test_invitations.py`, `e2e/journey.spec.ts` |
| 5 | Custom roles with scopes | 1 | Partial | `security/authz.py` | Tenant, branch, assigned-customer and own-record scopes verified in `test_rbac.py`, `test_research.py`. Warehouse scope works through the branch of the warehouse: `test_a_branch_sees_its_own_warehouse_only` |
| 5 | Tenant statuses; suspension blocks access and jobs; controlled export and recovery | 1, 8 | Verified | `domains/platform`, `domains/leaving` | `test_platform.py`, `test_outbox.py`, `test_suspended_can_take_its_records`, `test_after_closing_only_the_way_out_is_open` |
| 5 | Platform administrators see metadata only | 1 | Verified | role `ti_platform` | `test_rls.py` |
| 5 | Exceptional support access with approval, expiry, reason and trail | 8 | Verified | `platform/support.py`, `security/authz.py` | `test_support_needs_leave_and_only_looks`, `test_the_database_does_not_let_the_platform_approve`, `e2e/saas.spec.ts` |
| 5 | Default roles | 1 | Verified | `security/permissions.py` | `test_schema_invariants.py`. Their permissions grow with each phase |
| 5 | Deny by default, delegation limits | 1 | Verified | `domains/access/service.py` | `test_rbac.py`, `test_route_guards.py` |
| 5 | Maker-checker approvals | 2+ | Partial | `research/service.py` | Surveys, requests, orders, landed cost: `test_nobody_approves_what_they_prepared`, `test_nobody_approves_their_own_landed_cost`. Stock: `test_nobody_approves_their_own_adjustment`, `test_whoever_counted_does_not_decide`. Finance: its phase |
| 5 | Argon2id, reset tokens, MFA, throttling, rotation with reuse detection | 1 | Verified | `domains/identity` | `test_auth.py`, `test_mfa.py` |
| 5 | Web cookies, CSRF, origin allowlist | 1 | Verified | `api/deps.py` | `test_csrf.py` |
| 5 | Native token flow; Keychain or Keystore | 1, 2 | Partial | token endpoints, `src/native/tokens.ts` | API side verified in `test_auth.py`. Device side written, **never run on a device** |
| 6 | UUID, UTC, tenant_id, composite keys, forced RLS | 1 | Verified | `migrations/` | `test_schema_invariants.py`, `test_rls.py` |
| 6 | Transaction-local context, PgBouncer compatibility | 1 | Verified | `core/db.py` | `test_pgbouncer.py` |
| 6 | Runtime roles are not owner, superuser or BYPASSRLS | 1 | Verified | `10-roles.sh` | `test_schema_invariants.py` |
| 6 | NUMERIC money, unit conversions | 2 | Verified | `catalogue`, `research` | `test_rounding_is_half_up_not_float`, `test_physical_units_convert_exactly` |
| 7.1 | Dashboard, role-specific, filters, freshness | 3 | Partial | `domains/dashboard`, `features/overview` | Demand, businesses, interest, prices, opportunities and commitments verified in `test_dashboard_*`. Orders and shipments: `test_dashboard_shows_orders_and_shipments`. Stock: `test_who_sees_the_value`. Sales, gross profit and receivables: `test_dashboard_counts_returns_and_credits`. Finance: `e2e/finance.spec.ts` and the accounting tests |
| 7.2 | Mobile survey with all listed fields | 2 | Verified | `features/field` | `e2e/field.spec.ts`. Tested in Chromium at phone size, not on phones |
| 7.2 | Several observations kept, no overwriting | 2 | Verified | `observations` | `test_review_and_correction`, database grants |
| 7.2 | Price basis, comparable units and currencies | 2 | Verified | `research/service.py` | Normalisation tests in `test_research.py`. Prices with and without tax are kept apart, not converted |
| 7.2 | Demand separate from orders | 2 | Verified | `monthly_demand`, `commitment` | Labelled as the buyer's estimate everywhere |
| 7.2 | Duplicates and outliers | 2 | Verified | flags | `test_hints_for_the_reviewer`, `test_similar_customers_are_pointed_out` |
| 7.2 | Review with reasons and trail; only approved data counts | 2 | Verified | `review` | `test_only_approved_prices_count` |
| 7.2 | Assignment by area or customer | 2 | Verified | `assignments` | `test_marketer_sees_only_own_and_assigned_customers` |
| 7.2 | Monitoring of visits, quality and follow-ups | 2 | Partial | `/research/marketers` | `test_marketer_activity`. Counts only; no planned routes or completion targets |
| 7.2 | Consent-aware location, no tracking | 2 | Verified | `customers` | `test_location_needs_agreement` |
| 7.2 | Evidence of commitment | 2 | Partial | commitment, note, photos | A photo belongs to the survey, not to one commitment |
| 7.3 | Categories with typed attributes, units | 2 | Verified | `catalogue` | `test_attributes_are_checked_against_the_category` |
| 7.3 | SKU and barcode unique per tenant, packs | 2 | Verified | `variants` | `test_sku_and_barcode_are_unique_per_tenant_only` |
| 7.3 | Brands | 2, 4 | Partial | `/brands`, `ProductPage.tsx` | API verified in `test_catalogue.py`. The form offers them since Phase 4; no browser test saves one |
| 7.3 | Product photos and documents | 4 | Verified | `domains/documents` | `test_documents.py`. Listed as files; no picture gallery |
| 7.3 | Barcode scanning | 5 | Planned | | Lookup by code works in the API |
| 7.4 | Ranking with seven weighted parts, configurable, documented | 3 | Verified | `opportunities/scoring.py`, `docs/opportunity-scoring.md` | `unit/test_scoring.py`, `test_ranking_end_to_end_by_hand` |
| 7.4 | Missing inputs flagged, not invented | 3 | Verified | `scoring.total` | `test_missing_inputs_are_flagged_not_invented` |
| 7.4 | Count, recency, dispersion, confidence, commitments, margin, capital | 3 | Verified | `OpportunityOut` | Same tests, `e2e/opportunities.spec.ts` |
| 7.4 | Alternative suppliers and equivalent products | 3 | Verified | `sourcing.compare` | `test_comparison_ranks_by_landed_cost_and_finds_equivalents`. Equivalent means equal required attributes, not proven quality |
| 7.4 | Export, scenarios | 3 | Verified | `export_csv`, `scoring.project` | `test_export_is_safe_and_audited`, unit tests |
| 7.5 | Suppliers, quote history, MOQ, currency, Incoterms, lead time, comparison | 3 | Verified | `domains/sourcing` | `test_quote_is_converted_and_costed`, `test_quotes_are_history` |
| 7.5 | Supplier contacts, samples with checks, documents | 4 | Verified | `sourcing`, `quality`, `documents` | `test_supplier_contacts_are_kept_apart_and_expire`, `test_samples_and_checks`, `e2e/supply.spec.ts` |
| 7.5 | Requisition, order, approval, amendment, deposit and balance, receipt | 4 | Verified | `domains/purchasing` | `test_purchasing.py`, `e2e/supply.spec.ts`. Printable order added (Phase 6), supplier credit notes (Phase 7), no approval limits by amount |
| 7.6 | Shipments, partial and combined, milestones, customs state, documents | 4 | Verified | `domains/imports` | `test_shipment_across_orders_and_partial_shipments`, `test_milestones`. Entered by hand; no carrier or customs connection |
| 7.6 | Cost components, estimate and real, allocation, exchange rates kept | 4 | Verified | `imports/costing.py`, `docs/landed-cost.md` | `unit/test_costing.py`, `test_landed_cost_end_to_end_by_hand`, `test_estimates_are_settled_by_real_costs` |
| 7.6 | Duty and tax with effective dates and source | 4 | Partial | `charge_rates` | `test_charges_are_estimated_from_own_rates_only`. **No rates are supplied**. Exemptions and duty per unit are not modelled |
| 7.6 | Approval, adjustments, damage and shortage | 4 | Verified | `landed_costs` | `test_nobody_approves_their_own_landed_cost`, `test_landed_cost_end_to_end_by_hand`. Accounting rules not reviewed by an accountant |
| 7.7 | Warehouses, bins, hold, batches, barcode lookup, receipts into stock | 5 | Verified | `domains/inventory` | `test_inventory.py`, `e2e/stock.spec.ts`. Scanners that type work; the camera is not used |
| 7.7 | Immutable ledger, row locks, no negative or doubly promised stock | 5 | Verified | `inventory/ledger.py` | `test_books_balance_after_any_mixture_of_steps`, `test_parallel_*`, `test_the_database_keeps_the_rules_too` |
| 7.7 | Reservations, transfers with transit and shortage, counts, damage and adjustment approvals | 5 | Verified | `inventory/service.py` | `test_inventory.py`, `e2e/stock.spec.ts` |
| 7.7 | Reorder levels, ageing, reconciliation | 5 | Verified | `inventory/reports.py` | `test_reorder_levels_ageing_and_lookup`, `test_the_reconciliation_notices_a_difference` |
| 7.7 | Pick, pack, dispatch, returns of customers | 6 | Verified | `sales/deliveries.py` | `test_picking`, `test_the_oldest_expiry_is_picked_and_expired_goods_stay`, `test_goods_that_were_not_invoiced_come_back`, `e2e/sales.spec.ts` |
| 7.7 | Stock costing, FIFO or weighted average, late landed costs | 5 | Verified | `inventory/valuation.py`, `docs/stock-costing.md` | `test_fifo_by_hand`, `test_weighted_average_by_hand`, `test_landed_cost_reaches_stock_and_goods_that_are_gone`. Rules not reviewed by an accountant |
| 7.8 | Prospect, quotation, order, approval thresholds, discounts, credit limits | 6 | Verified | `sales/orders.py` | `test_sales.py`, `e2e/sales.spec.ts` |
| 7.8 | Partial delivery, backorders, cancellations, returns, credit notes | 6 | Verified | `sales/orders.py`, `sales/billing.py` | `test_backorder`, `test_cancel_and_close`, `test_credit_limits_of_an_invoice` |
| 7.8 | Invoice numbers, no duplicates, immutable, pro forma apart | 6 | Verified | `sales/billing.py`, migration 0015 | `test_invoice_numbers_have_no_gaps`, `test_an_invoice_is_posted_once`, `test_the_database_itself_refuses_to_change_an_invoice`, `test_papers_say_what_they_are` |
| 7.8 | PDF papers, authorised download, share sheet | 6 | Partial | `sales/pdf.py`, `components/Paper.tsx` | Papers verified. Sharing tested only against a stand-in, never on a phone or with WhatsApp |
| 7.8 | Proof of delivery with privacy controls | 6 | Verified | `documents`, `privacy/service.py` | `test_proof_of_delivery`, `test_names_and_photos_of_deliveries_expire` |
| 7.9 | Receivables, deposits, part payments, allocation, ageing, statements; cash, bank and M-Pesa as records | 6 | Verified | `sales/billing.py` | `test_allocation`, `test_statement_and_ageing`, `test_credit_on_a_paid_invoice_gives_the_money_back_to_the_account` |
| 7.9 | Tax invoice through eTIMS | 7 | Partial | `connections/fiscal.py`, `integrations/fiscal.py` | Queue, codes, retries and credit notes verified with a **sandbox** in `test_connections.py`. No real adapter, no certification. An invoice from here is not a tax invoice, and says so |
| 7.9 | Chart of accounts, balanced double entry, closed periods, reversals | 7 | Verified | `accounting/posting.py`, migration 0017 | `test_from_purchase_to_refund_by_hand`, `test_an_import_in_dollars_by_hand`, `test_the_database_refuses_entries_that_do_not_balance_or_change`, `test_months_close_in_order_and_stay_closed`. **Not reviewed by an accountant** |
| 7.9 | Expenses with approval, payables, refunds, supplier credits | 7 | Verified | `accounting/service.py` | `test_accounting.py`, `e2e/finance.spec.ts` |
| 7.9 | Bank and M-Pesa reconciliation | 7 | Verified | `accounting/bank.py` | `test_bank_statement_by_hand`, `e2e/finance.spec.ts`. From CSV files. No real statement of a Kenyan bank was tried |
| 7.9 | Profit and loss, balance sheet, cash flow, trial balance, tax report, export | 7 | Verified | `accounting/reports.py` | Hand-worked tests, `test_the_books_agree_with_the_records_after_anything` |
| 7.9 | Payment adapters with signed webhooks, safe to repeat | 7 | Partial | `connections/payments.py` | `test_only_a_fresh_genuine_signature_counts`, `test_a_repeated_message_counts_once`. **Sandbox only**, no real provider |
| 7.7 | Replenishment suggestions | 7 | Verified | `inventory/replenishment.py`, `docs/replenishment.md` | `test_replenishment.py`. No seasons, no forecast |
| 7.10 | SaaS administration: plans, quotas, flags, switches, sessions, health, offboarding | 1, 8 | Verified | `domains/platform`, `domains/leaving` | `test_saas.py`, `test_leaving.py`, `e2e/saas.spec.ts`. Billing by hand; no provider. No prices exist |
| 8 | Margin, markup, break-even, Decimal, rounding, missing and zero values, versions | 3 | Verified | `opportunities` | `unit/test_scoring.py` |
| 8 | Real landed cost, tax funding | 4 | Verified | `imports/costing.py` | Money needed includes recoverable tax. Same tests as 7.6 |
| 8 | Working capital, operating profit | 7 | Verified | `accounting/reports.py`, `dashboard/finance.py` | Operating profit, money, receivables and payables from the books. `test_from_purchase_to_refund_by_hand`. The estimate for single products stays simplified |
| 9 | Versioned REST, commands, problem details, correlation IDs | 1 | Verified | `main.py` | `test_auth.py`, `docs/api/openapi.json` |
| 9 | Pagination, idempotency, optimistic versioning | 1 | Verified | `core/` | `test_tenancy.py` |
| 9 | Private attachments | 2 | Verified | `/photos/{id}` | Checked on every request instead of signed URLs (ADR-0013). `test_photo_is_cleaned_and_private` |
| 9 | Liveness and readiness | 0 | Verified | `/health/*` | `test_tenancy.py` |
| 10 | Responsive layout, role-specific menus, accessible | 1 | Verified | `frontend/src/layouts` | axe and overflow checks in `e2e/accessibility.spec.ts`, `tests/ui.test.tsx`. Not tested with a screen reader |
| 10 | Scoped query keys, no persistent sensitive cache | 1 | Verified | `security/session.ts` | `e2e/isolation.spec.ts` |
| 10 | Installable PWA | 1 | Partial | `vite.config.ts` | Service worker and its contents verified. Installation not tested on a device |
| 10 | Capacitor Android and iOS | 2, 8 | Partial | `frontend/android`, `frontend/ios`, `workflows/native.yml` | Settings checked by `tests/phase8.test.tsx`. **Never compiled** |
| 10 | Offline store and sync, browser | 2 | Verified | `src/offline` | `tests/offline.test.ts`, `e2e/field.spec.ts` |
| 10 | Offline store, native encrypted SQLite | 2 | Partial | `nativeStore.ts`, `database.ts` | SQL verified on real SQLite; plugin and encryption not run |
| 10 | Conflicts, manual sync, safe sign-out | 2 | Verified | `sync.ts`, `AppShell.tsx` | Same tests |
| 11 | Redis separation, TTLs, fail closed, versioned permission cache, users with limited rights | 1, 8 | Verified | `core/redis.py`, `docker/redis/config.sh` | `test_tenancy.py`, `test_rbac.py`, `test_redis_users`. No TLS inside one host |
| 11 | Jobs with context, retries, backoff, dead letters | 1 | Verified | `workers/` | `test_outbox.py` |
| 12 | Gateway, adapter, limits, retries, budget, opt-out | 3 | Partial | `backend/app/ai` | `test_ai.py`, `unit/test_ai_units.py`. **Never called the real Gemini**: no contract |
| 12 | Read-only typed tools, server-side rights, redaction, provenance | 3 | Verified | `ai/tools.py`, `ai/answer.py` | `security/ai-evals`, also confirmed to fail when a control is removed |
| 12 | Adversarial tests | 3 | Verified | `security/ai-evals` | Hostile scripted models. Quality and safety of a real model's answers not evaluated |
| 12 | Agents: market intelligence, supplier comparison, business assistant | 3 | Partial | `AGENTS` | Run with the sandbox only |
| 12 | Agent: import planning | 4 | Partial | `AGENTS`, `ai/tools.py` | `test_import_planning_reads_orders_and_costs_without_names`, with the sandbox only |
| 12 | Agent: inventory planning | 5 | Partial | `AGENTS`, `ai/tools.py` | `test_inventory_planning_shows_value_only_to_those_who_may_see_it`, with the sandbox only |
| 12 | Agent: sales | 6 | Verified | `ai/tools.py` | `test_sales_assistant_hides_customers_from_the_model_and_costs_from_the_person`. Sandbox only |
| 12 | Agent: finance | 7 | Verified | `ai/tools.py` | `test_finance_assistant_names_nobody_to_the_model`. Sandbox only |
| 12 | Agent: document extraction | After a contract with a model | Planned | | Needs a real model |
| 13 | Threat model | 0 | Verified | `security/threat-model/` | Reviewed each phase |
| 13 | TLS, HSTS, CSP, CORS, limits | 1 | Verified | `infrastructure/nginx` | Checked against a running Nginx, see `PROGRESS.md` |
| 13 | Upload checks, quarantine, malware scanning | 2, 4 | Verified | `research/images.py`, `integrations/` | `test_bad_files_are_refused`, `test_documents.py`. ClamAV was also run for real once with test signatures of our own, not with the official database |
| 13 | SSRF protection | 3, 9 | Verified | `ai/provider.py`, `ansible/roles/base` | One fixed host, no redirects, no address from users anywhere. Firewall tried from inside a container on a throwaway server |
| 13 | Hardened containers | 0, 9 | Partial | `infrastructure/docker` | Built and run, with firewall for outgoing traffic, on **stand-ins for the base images**. Official ones not built here |
| 13 | Append-only audit | 1 | Verified | `domains/audit` | `test_rls.py`, `test_tenancy.py` |
| 13 | Security alerts, also for attempts to gain rights, outsiders and runaway AI | 8, 9 | Partial | `observability/alerts.yml` | 24 alerts with rule tests. **No receiver is set** |
| 13 | Independent penetration test | after 9 | Planned | | Needs a firm. Own review: `reviews/phase-9-security-review.md` |
| 14 | Minimal data, retention, erasure on request | 2 | Verified | `domains/privacy` | `test_retention_job`, `test_erase_people_on_request` |
| 14 | Requests of people with deadlines, copy of their data, versioned notices, record of processing | 8 | Verified | `privacy/requests.py` | `test_leaving.py` (requests, finding, notices), `e2e/saas.spec.ts`. Free text and files are not searched |
| 14 | Text of the notice, DPIA, registration, legal review, review of the transfer to an AI provider | before pilot | Planned | `docs/privacy/processing-inventory.md` | Needs a qualified person |
| 15 | Compose, Nginx | 0, 9 | Verified | `compose.yaml` | Whole stack run, 44 browser tests against it. Base images: see hardened containers |
| 15 | CI checks | 0 | Partial | `.github/workflows` | Same commands run locally; workflows linted, never run on GitHub |
| 15 | Staging, deployment by digest, approval, health checks, rollback | 9 | Partial | `workflows/deploy.yml`, `deploy/ti-release` | `scripts/test-release.sh` for real, also over SSH to a throwaway server. **No real staging, workflow never run** |
| 15 | Ansible | 9 | Partial | `infrastructure/ansible` | Twice on a throwaway Ubuntu 24.04, second run without changes. No real provider, no Let's Encrypt |
| 15 | ZAP | 9 | Verified | `tests/security` | Active scan, signed in, 130,000 requests, every claim repeated |
| 16 | Metrics, JSON logs, correlation | 0 | Verified | `core/middleware.py`, `core/logging.py` | `test_tenancy.py`, `unit/test_security.py` |
| 16 | Prometheus, Grafana, Loki, Tempo, alerts | 8, 9 | Partial | `infrastructure/observability`, `core/telemetry.py` | `test_monitoring.py`, `alerts.test.yml`. Run in containers with stand-ins; Grafana itself never started |
| 16 | Encrypted backups, WAL archiving, restore drills, RPO 15 min, RTO 2 h | 8, 9 | Partial | `docker/postgres/backup.sh` | `scripts/test-backup.sh`; drill with 1.3 GB: 77 s, 31 s lost. No real second place, not 50 GB |
| 16 | p95 below 300 ms, 1,000 people at once, 1,000 organisations | 9 | Partial | `tests/load` | **200 people reached, 1,000 not**, on 2 CPU with everything on one machine. 1,002 organisations and 20,000 people in the database |
| 17 | Negative and isolation tests before business modules | 1 | Verified | `tests/` | Also confirmed to fail when RLS is removed |
