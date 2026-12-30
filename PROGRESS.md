# Progress

Last updated: 2026-12-29. **At the Phase 9 gate, waiting for the owner's review. Nothing is deployed anywhere.**

What only the owner can decide: [open questions](docs/open-questions.md). What is missing before launch: [checklist](docs/go-live.md).

| Phase | State |
|---|---|
| 0 Foundation | Built. Containers run on stand-ins for the base images. GitHub workflows not yet run |
| 1 Tenancy and identity | Built, [reviewed](docs/reviews/phase-1-review.md), 20 findings fixed |
| 2 Catalogue, customers, field research | Built and tested. Native app never compiled. Field pilot not done |
| 3 Opportunities, dashboard, AI gateway | Built and tested. **No AI model has ever been called**: the assistant runs on a sandbox until Gemini is contracted |
| 4 Purchasing, imports, landed cost, samples, documents | Built and tested. **Costing rules not reviewed by an accountant. No duty rates are supplied** |
| 5 Warehouses, stock, reservations, transfers, counts | Built and tested. **Stock value rules not reviewed by an accountant** |
| 6 Prices, quotations, orders, deliveries, invoices, credit notes, customer payments, PDF papers | Built and tested. **Not connected to eTIMS: its invoices are not tax invoices. Not reviewed by an accountant** |
| 7 Books, expenses, reports, bank statements, connections, what to buy | Built and tested. **Not reviewed by an accountant. eTIMS and payment connections are sandboxes: nothing reaches KRA, Safaricom or a bank** |
| 8 Plans, support access, privacy requests, leaving, monitoring, backups, native projects | Built and tested. **Alerts reach nobody yet, backups stay on one machine, native app never compiled, legal texts not reviewed** |
| 9 Launch readiness | Built and tested as far as possible without a server. **No staging, no production, no penetration test, no acceptance tests. 1,000 people at the same time not reached** |

## Test results
Run on 2026-12-29 for Phase 9, on a 2-core Ubuntu 24.04 machine. The first three rows are from a clean copy, as an ordinary user, following the README.
**Docker Hub cannot be reached here. The images were built with our Dockerfiles on stand-ins for the official base images, made from Ubuntu packages.**

| Check | Command | Result |
|---|---|---|
| Backend tests | `make test` | 722 passed, 94% coverage |
| Frontend unit tests | `make test` | 69 passed |
| Lint, types, migration drift | `make lint`, `alembic check` | Clean |
| Browser tests against the containers | `make e2e` | 45 passed, 3 skipped (tests meant for only one of the two screen sizes). Chromium only. Includes accessibility checks of all new pages |
| Backup in two places, trial restore from both, wrong password, damaged file, first place lost, back to a moment | `make test-backup` | All passed, on a small database of its own |
| Releases: first, with a change of the database, one that does not start, going back, refusals | `make test-release` | All 5 passed, with real signatures and TLS |
| Server set up with Ansible, on a throwaway Ubuntu 24.04 | manual | Second run changes nothing. Three releases over SSH with the restricted key, one way back, a restart of the server |
| Restore drill: all containers killed while 100 people work, data and first repository deleted | manual | [77 s until people could work, 31 s lost](docs/runbooks/backup-and-restore.md#drill), 1.3 GB |
| OWASP ZAP, active, signed in | [how](docs/runbooks/security-scan.md) | About 130,000 requests, no server error, no confirmed finding |
| Load with 1,000 organisations | [how and results](docs/runbooks/load-testing.md) | **95 % under 300 ms up to 200 people at the same time, not at 1,000.** No answer from a wrong organisation |
| Alert rules | `promtool test rules` | All 24 fire when they should, and a healthy system is silent |
| Monitoring run together: API with two processes, worker, Prometheus, Alertmanager, Loki, Alloy, Tempo, exporters | manual, as programs | Metrics, logs, traces and an alert for a late backup arrived. Every query of the dashboard returned data. No email address, password or address with a query in logs or traces |
| Refusals removed one at a time in platform, leaving, privacy, documents and access | script, on copies | 65 of 85 noticed at first. Tests were added for 14; the other 6 are covered by tests outside of the selection or are a second barrier |
| API fuzzing (Schemathesis), new endpoints | manual | 4,117 requests on 61 operations as owner and as platform administrator: no 5xx |
| Upgrade of a filled Phase 7 database | manual | Works, also with a plan name that is no longer allowed |
| Hostile model and hostile content | part of `make test` | All passed, see [`security/ai-evals`](security/ai-evals/README.md) |
| Books against records after random mixtures | part of `make test` | All passed |
| Semgrep, Bandit, gitleaks, actionlint | manual and `make scan` | No real finding |
| Compose file | `docker compose config`, Trivy (configuration only) | Valid, no finding. Images were not scanned: stand-ins say nothing about the official ones |
| pip-audit | `make scan` | **1 accepted advisory**, see below |
| npm audit | `make scan` | 0 |

### Speed of earlier phases
Single requests, one organisation with 3,000 stocked products, 60,000 batches and 400,000 movements.

| Request | Time |
|---|---|
| **Copy of all records, 100,000 orders, 766,000 records** (one worker) | 66 s, 94 MB, 14 MB more memory |
| Everything that Prometheus asks the database, same data | 24 ms |
| **Books, with 100,000 orders, 259,000 entries and 716,000 lines** (service only, while other tests ran) | |
| Posting the whole history | 6 minutes, in steps of about 5 s |
| Posting when there is nothing new | 0.5 s |
| Profit, tax, trial balance, cash flow of a year | 0.15 to 0.3 s |
| Balance sheet / check of the books | 0.5 s / 0.6 s |
| Journal, search in it, accounts | 0.04 to 0.24 s |
| Finance part of the dashboard, bank position | 0.3 s |
| **Sales, with 100,000 orders and 99,000 invoices of 5,000 customers** (service only, without HTTP, while other tests ran) | |
| Order, invoice, customer account | 11 to 17 ms |
| Lists and search as owner / as salesperson | 3 to 157 ms / 32 to 161 ms |
| Owed by customers, orders to pick | 54 to 64 ms |
| Sales part of the dashboard | 0.17 to 0.32 s |
| **Phase 5, not measured again** | |
| Stock list, search, ageing, reorder list | 100 to 150 ms |
| Stock of one product, movements, code lookup | 10 to 25 ms |
| Check of the books | 0.6 to 0.8 s |
| Dashboard | 0.16 to 0.37 s |
| Lists of orders and shipments with 20,000 orders (Phase 4) | 6 to 13 ms |
| Ranking with 600,000 surveyed prices, 30 / 90 / 180 / 365 days (Phase 3) | 0.3 / 1.0 / 1.3 / 3.4 s |

The ranking is **over the 300 ms target** for organisations of that size when it is opened the first time. A slow result is now kept for a minute.

## Defects found and fixed in Phase 9
| Found by | Defect |
|---|---|
| Working through a lost machine | **A second place for backups would have received the log but never a backup.** Nothing could have been restored from it |
| Restore drill | **The command in the runbook to restore could not write to the data.** After a restore the other repository refused the log |
| First start of the images | **The workers could not start** without the packages for development |
| Release test | The first version of `ti-release` ended without a word on a new server, and went on after a failed download |
| Same | An older program does not know the newer database and refused to start when going back |
| Looking at the log of the scan | The first ZAP scan was not signed in and still looked like a success |
| Load test | One line of the log in fourteen was glued to another |
| Same | The ranking of a very large organisation was worked out again each time |
| Reading the settings | IPv6 visitors would have shared one address; PostgreSQL was set for a tiny machine |
| Comparing with the specification | Alerts for attempts to gain rights, for outsiders and for a runaway assistant were missing |

## Defects found and fixed in Phase 8
| Found by | Defect |
|---|---|
| Reading the command, then a test | **`reencrypt-secrets` left out the secrets of payment connections.** Removing the old key as the runbook said would have broken all of them. Since Phase 7 |
| Trying a damaged backup | pgBackRest reports damage and still ends with success. The first version of the script would have called it a good backup |
| Trying to restore | A trial server with ordinary settings refuses to start when the live server allows more connections |
| Running the monitoring for real | With two API processes the state of the system appeared twice, once with an old value |
| Same | The new Redis user could not count, so nobody could sign in |
| Same | The alert for a full disk fired for read-only file systems |
| Same | The line of the log had no number of its trace |
| Refusals removed one at a time | Support access without a second factor and removing bills after approval were refused, but no test said so |

## Defects found and fixed in Phase 7
| Found by | Defect |
|---|---|
| Test of a voided receipt | A change of price after goods arrived stayed in the books when the receipt was voided |
| Working through the locks | A cost of a shipment could be voided although it was paid |
| Same | An order could change its currency after goods had arrived, and an organisation its currency with prices or books in place |
| Looking at the balance sheet | Money paid before goods arrive made the debt to other suppliers look smaller. Now it is shown as something owned |
| Accessibility tests | The journal scrolled sideways on phones |
| Looking at the screen | With a day of sales, "lasts 19 days" was shown as if it were known |

## Defects found and fixed in Phase 6
| Found by | Defect |
|---|---|
| Working through returns by hand | The cost of goods could be lost when goods from two deliveries with different costs came back |
| Test of credit notes | Approving one failed, because it was saved for a moment without its number |
| Test of access | Merging customers answered marketers with a detailed error instead of a refusal |
| Looking at the papers | The price was before tax and the amount of the line with tax. Now both follow the price list |
| Packaging | Files of the fuzzing tool had been included in the Phase 5 package. They held no secrets |

## Defects found and fixed in Phase 5
| Found by | Defect |
|---|---|
| Test with parallel approvals | Taking out more than the whole organisation holds gave a server error instead of a refusal |
| Looking at the screen | Movements of one posting were listed in random order |
| Volume check | The ledger list would have left out a line if the name of the person could not be shown |

Phase 4 found: papers of a landed cost could be deleted while it waited for approval, a wholly refused shipment counted as not received, weaker policy on
downloads. Earlier phases: the history of this file and [the review](docs/reviews/phase-1-review.md).

## Not verified
- **The books:** no accountant has seen the accounts, the mapping of records to entries, or a report.
- **eTIMS and payments:** no real service was ever called. Only sandboxes of our own answered.
- **Bank statements:** tried with files made up here, not with one of a Kenyan bank or from the M-Pesa portal.
- How long refused payment messages take, so whether the time tells an unknown address from a wrong signature.
- **Invoices and taxes:** no accountant or tax adviser has seen the wording, rounding, numbering or the date that decides the tax rate. All rates in tests and demonstration data are invented.
- **Sharing by WhatsApp or mail:** tested only against a stand-in for the share sheet. In the native Android app sharing and downloading may not work at all.
- PDFs were looked at on screen, not printed.
- **Gemini:** the adapter follows the public documentation and was tested against a fake server. No real call was made, so the
  accepted request format, answer quality, real token use and cost are unknown.
- Landed cost rules by an accountant, and any duty rate. The browser and tests use invented ones.
- Whether the scoring thresholds and scenario defaults suit the business. They are the implementer's choices.
- **Native app:** both projects are in the repository, but nothing was compiled or run on a device. That includes encrypted SQLite and
  the Keychain and Keystore. The build workflow has never run. See [`docs/runbooks/native-app.md`](docs/runbooks/native-app.md).
- **Grafana**, ClamAV in its container with official signatures, and an alert that reaches a person.
- **Backups** to real storage elsewhere, and of a database of 50 GB.
- The days for answering requests, the notice texts and the plan for incidents: written by the implementer, read by no lawyer.
- **The official base images.** Docker Hub was unreachable, so versions and small differences in them are untested.
- Real phones, Safari, Firefox, screen readers, PWA installation.
- A real server, provider, name and certificate from Let's Encrypt. A real mail provider. A second server to fall back on. Penetration test. Legal review.
- Load from another machine, for hours, or with more CPUs.
- All reviews and tests so far were made by the author of the code.

## Outstanding issues
| Issue | Severity | Plan |
|---|---|---|
| **Alerts reach nobody** until a receiver is set, and a host that is down cannot report itself | High before launch | Owner chooses a service |
| **Backups are on the same machine** as the data | High before launch | Owner chooses a second place |
| **The text of the privacy notice.** There is a place for it now, and drafts in the demonstration data. Real organisations start without one | High for the pilot | Owner, with a qualified person |
| **Invoices are not sent to KRA eTIMS.** Kenyan sellers have to issue each one there as well. Every paper says so | High | Decision of the owner |
| Retention periods, contact fields and days for requests were chosen by the implementer | High for the pilot | Legal review |
| Erasing 90 days after closing, although tax law asks for years of records. The owner is told to take a copy | Medium | Legal review |
| "Find a person" does not look into notes, files, expenses and bank statements. The screen says so for notes | Medium | People look through them |
| Activity logs and notes have no end date | Medium | Legal review |
| One person can reverse a payment or change the bank details printed on invoices. Both are in the activity log | Medium | Owner to decide on a second person |
| Signed delivery notes are not erased when a customer asks for erasure | Medium | Legal review |
| Names typed into questions, remarks or product names would reach an AI provider | Medium once Gemini is on | Notice on screen; remarks off by default |
| Photos in PostgreSQL enlarge database and backups, about 30 GB per 100,000 | Medium | Review at 50 GB (ADR-0013) |
| Unsent drafts can be read by someone who uses an unlocked browser | Medium, accepted | ADR-0014 |
| **An organisation with one person cannot approve its own orders or landed costs.** On purpose (ADR-0020) | Medium for very small firms | Owner to confirm |
| Contacts at suppliers abroad and names in uploaded papers | Medium | Same legal review |
| **People who count can look up the quantity on the stock page.** The count itself hides it | Medium | Owner to decide: take `stock:read_all` from attendants, or accept it |
| Passwords are not compared with known leaks | Medium | Owner to decide, asks an outside service |
| The update from Phase 7 needs new lines in `.env` and one script as superuser | Expected | [How](docs/runbooks/local-development.md#update-from-phase-7) |
| CVE-2026-137940 in Pillow, no fix available. Needs ImageMath and a crafted TIFF; neither is used and a test refuses TIFF | Low, accepted | Update when fixed |
| Ranking slow for very large organisations, first time in a minute | Low for now | Summary table (ADR-0017) |
| **1,000 people at the same time are not reached** on 2 CPU | Medium | Measure on the real server; more CPUs before the 200th person |
| One server: a release interrupts for about 20 seconds, a defect for hours | Medium | Enough for a pilot |
| `style-src 'unsafe-inline'` in the CSP | Low, accepted | [Review](docs/reviews/phase-9-security-review.md) |
| Chinese characters are printed as boxes in PDFs; reports only on screen and as CSV | Low | If wanted |
| Value is per organisation, not per warehouse; stock cannot be written down to a lower value | Low | Accountant |

## Next steps
1. Owner: answer [group A of the open questions](docs/open-questions.md), then run the project once with Docker and on GitHub.
2. Staging: server, Ansible, first release, load from another machine, [acceptance tests](docs/acceptance-tests.md).
3. At the same time accountant (group B) and lawyer (group C).
4. Penetration test on staging, findings fixed.
5. The [checklist](docs/go-live.md), then the owner approves production.
