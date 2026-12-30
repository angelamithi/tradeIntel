# Phased backlog and implementation plan

One vertical slice at a time: migration, service, API, interface, permissions, tests, docs. Each phase ends with a review.

## Phase 0: foundation (done, see gaps in PROGRESS.md)
Documents, repository, local services, Docker, CI, health endpoints.

## Phase 1: tenancy and identity (done)
Tenants, users, sessions, MFA, invitations, roles, branches, audit, platform console, isolation tests.

Reviewed on 2026-12-28, see [the review](reviews/phase-1-review.md). Carried forward: breached-password check (see Phase 8).

## Phase 2: catalogue, customers and field research (done)
Categories with typed attributes, products, variants, packs, exchange rates; customers, assignments, follow-ups; surveys with
offline recording, review and correction, photos; retention and erasure.

Decisions taken: photos in PostgreSQL (ADR-0013), offline in browser and app (ADR-0014), contact data and retention (ADR-0015).

Left over:
| Item | Target |
|---|---|
| Build and test the native app on real devices | before the pilot |
| Text of the privacy notice (entered under Settings, Privacy), legal review | before the pilot |
| Field pilot with real marketers. Cannot be done by development | owner |
| Edit or merge customers recorded twice | 6 |

## Phase 3: opportunity ranking, dashboard, AI gateway (done)
Suppliers and offers, comparison by landed cost, deterministic scoring, scenarios, saved lists, export, dashboard, AI gateway with
sandbox and Gemini adapter, limits, switches, adversarial evaluations. Base currency locked once amounts exist.

Left over:
| Item | Target |
|---|---|
| Gemini: contract, transfer review, model, budget, key ([ADR-0018](adr/0018-ai-gateway.md)) | owner |
| First real calls to Gemini, and answers judged by people | after that |
| Firewall rule for the AI worker | with the server setup (9) |
| Other agents of section 12 | with their data (6 to 7) |
| Summary table for the ranking, if organisations pass about 150,000 surveyed prices in the chosen period | when needed |

## Phase 4: procurement and imports (done, waiting for review)
Supplier contacts, samples and quality checks, documents with scanning, requisition to receipt, payments to suppliers, shipments, costs,
landed cost with approval and adjustments, own duty rates, import planning agent. Also the brand choice and survey currency left over from Phase 2.

Left over:
| Item | Target |
|---|---|
| Accountant reviews [the landed cost rules](landed-cost.md) and [ADR-0021](adr/0021-landed-cost.md) | before Phase 5 |
| Rates and HS codes entered and checked by the clearing agent | owner |
| Reading invoices with AI | after Gemini is contracted |
| Approval limits by amount | if wanted |

## Phase 5: warehouse (done, waiting for review)
Warehouses, bins, hold, batches, ledger, stock value by the chosen method, reservations, transfers, blind counts, corrections with approval, reorder levels,
ageing, reconciliation, inventory planning agent.

Left over:
| Item | Target |
|---|---|
| Accountant reviews [stock costing](stock-costing.md) | before Phase 6 books real sales |
| Scanning with the phone camera, printed labels for batches and bins | if wanted |
| Counting without a connection (the specification forbids offline stock adjustments) | not planned |

## Phase 6: sales (done, waiting for review)
Price lists, quotations, orders with approval and credit limits, reservation, picking, deliveries, returns, invoices, credit notes, customer payments, statements, PDF documents, sales agent,
merging of customers recorded twice.

Left over:
| Item | Target |
|---|---|
| Accountant reviews [sales, invoices and payments](sales.md) and [ADR-0025](adr/0025-invoices-and-tax.md) | before real invoices |
| Chinese characters in PDFs (another font, about 10 MB) | if wanted |
| Reminders to customers, sales by salesperson, commission | if wanted |
| Merging customers who both have sales documents | if wanted |

## Phase 7: finance and integrations (built, waiting for review)
Books from records, months, expenses, refunds, what is owed, bank statements, reports, sandboxes for a tax authority and payments, what to buy next.

**Decisions of the owner**
| Question | Until then |
|---|---|
| Accountant reviews `accounting.md`, `sales.md`, `stock-costing.md`, `landed-cost.md` | Reports are for orientation |
| eTIMS: own certification, a certified integrator, or by hand | By hand, sandbox only |
| Payment provider | Sandbox and CSV import |
| Second person also for reversing payments and changing the bank details on invoices | One person, audited |

**Moved on**
| Item | Phase |
|---|---|
| Real eTIMS adapter with QR code on the PDF; M-Pesa adapter with query; bank feeds | After the decisions |
| Accounts in other currencies, revaluation of open debts, withholding tax | After the accountant's review |
| Extraction of data from documents by AI | After a real model is contracted |

## Phase 8: SaaS and operations (done)
Plans, limits, parts left out, charges by hand, support access with leave, sessions, messages and switches for incidents, health page; copy of all records, closing, erasing; requests about personal data,
notices, record of processing; metrics, traces, alerts, dashboard; encrypted backups with trial restores; Redis users; native projects with a build workflow; bills on expenses.

**Decisions of the owner**
| Question | Until then |
|---|---|
| Prices of the plans, and how customers pay for TradeIntel | No price, charges by hand |
| Where alerts go, and a check from outside | Nobody is told |
| A second place for backups | Same machine only |
| 30 days to close and 90 to erase | As built |

**Moved on**
| Item | Phase |
|---|---|
| Reports as PDF and by email, logo on papers | if wanted |
| Check of passwords against known leaks (asks an outside service) | Owner to decide |
| Retention of the activity log and of notes | After legal review |
| TLS between hosts | With more than one host |

## Phase 9: launch readiness (built, waiting for review)
Containers run and tested, Ansible for servers, signed releases with backup and automatic way back, workflows for staging and production, ZAP, load test with 1,000 organisations, restore drill, review,
three more alerts, acceptance tests, checklist.

**All decisions of the owner from all phases: [open questions](open-questions.md).** What has to be done before launch: [checklist](go-live.md).

**Moved on**
| Item | When |
|---|---|
| 1,000 people at once under 300 ms: more CPUs, database on its own machine, measured there | Before the 200th person at the same time |
| Summary table for the ranking of very large organisations (ADR-0017) | With the first organisation above 50,000 visits a year |
| Posting to the books in one task for each organisation | Above 1,000 organisations |
| Releases without interruption, second server, copy of the database | When 20 seconds or a lost server are no longer acceptable |
| `style-src 'unsafe-inline'` | With the penetration test |
