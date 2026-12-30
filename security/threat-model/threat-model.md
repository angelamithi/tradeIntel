# Threat model

Method: STRIDE per trust boundary, with an LLM/agent section. Reviewed at every phase gate.
References: OWASP ASVS, OWASP API Security Top 10, OWASP MASVS, OWASP LLM guidance, MITRE ATLAS.

Status key: **Done** = implemented, with an automated test named. **Partial** = implemented with a stated gap.
**Planned** = not implemented.

## 1. Assets

| Asset | Why it matters |
|---|---|
| Tenant commercial data (supplier costs, margins, customers) | Exposure to a competitor on the same platform is the worst realistic outcome |
| Credentials, sessions, MFA secrets | Account takeover |
| Role and permission data | Privilege escalation |
| Audit trail | Detection and dispute evidence |
| Personal data (staff, buyers, contacts, GPS) | Kenya Data Protection Act 2019 |
| Financial and stock ledgers (later) | Fraud, misstatement |
| AI budget and tool access | Denial of wallet, exfiltration |

## 2. Trust boundaries

```mermaid
flowchart LR
  U([Untrusted browser or device]) ==>|B1| NG[Nginx]
  NG ==>|B2| API
  API ==>|B3| DB[(PostgreSQL)]
  API ==>|B4| R[(Redis)]
  R ==>|B5| W[Worker]
  W ==>|B6| EXT[External providers]
  T1[Tenant A] -.->|B7| T2[Tenant B]
  PA[Platform admin] -.->|B8| T1
  CI[GitHub Actions] ==>|B9| DEP[Registry and hosts]
```

## 3. Attackers considered

Anonymous internet user; malicious member of another tenant; low-privilege insider; over-curious platform
administrator; thief of a device or session; compromised dependency or CI job; author of malicious content that
an AI agent later reads.

## 4. Threats and controls

### Identity (B1, B2)
| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-01 | Credential stuffing | Argon2id; Redis throttle per account and per IP; same response for unknown and wrong | Done `test_auth.py` |
| T-02 | Account enumeration | Uniform login and reset responses; dummy hash verification for unknown users | Done `test_auth.py` |
| T-03 | Refresh token theft | Single-use rotation; reuse revokes the whole session | Done `test_auth.py` |
| T-04 | Token theft through XSS | HttpOnly cookies; tokens never placed in web storage or in web response bodies; CSP | Done `test_auth.py`, `e2e/isolation.spec.ts` |
| T-05 | CSRF | SameSite=Strict, Origin allowlist, session-bound token header | Done `test_csrf.py` |
| T-06 | MFA bypass or replay | Privileged permissions are unusable without an MFA-verified session; TOTP step recorded, each code usable once | Done `test_mfa.py` |
| T-07 | Session store outage used to skip checks | Redis errors return 503 | Done `test_tenancy.py` |
| T-08 | Stolen invitation | 256-bit single-use token, stored hashed, expires; an existing account must be signed in as the invited address | Done `test_invitations.py` |

### Tenant isolation (B3, B7)
| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-10 | IDOR using another tenant's ID | RLS; foreign rows return 404 | Done `test_isolation_api.py` |
| T-11 | Forgotten `WHERE tenant_id` | Forced RLS | Done `test_rls.py` |
| T-12 | Pooled connection carries another tenant's context | Transaction-local settings | Done `test_pgbouncer.py` |
| T-13 | Cross-tenant foreign key | Composite foreign keys | Done `test_rls.py`, `test_schema_invariants.py` |
| T-14 | Cached permissions reused across tenants or after change | Key has tenant, user and `authz_version`; membership read from the database every request | Done `test_rbac.py` |
| T-15 | Worker acts for the wrong or a suspended tenant | Handler sets context from the event and rechecks tenant status | Done `test_outbox.py` |
| T-17 | A browser tab still showing tenant A acts on tenant B after a switch in another tab | Client sends the tenant it shows; mismatch gives 409; tabs reload on change | Done `test_isolation_api.py`, `e2e/isolation.spec.ts` |
| T-16 | Compromised process sets another tenant's context | RLS cannot stop code already running as `ti_app` with arbitrary SQL. Limited by parameterised queries, role separation and scanning | **Residual risk, accepted for now** |

### Authorisation (B2)
| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-20 | Granting rights one does not hold | Role edits and assignments must be within the actor's own permissions and scope | Done `test_rbac.py` |
| T-21 | Changing own roles; removing the last owner | Both rejected; checks serialised by a lock on the tenant row | Done `test_rbac.py`, `test_concurrency.py` |
| T-22 | Unprotected new endpoint | Test enumerates all routes and fails on any without a declared guard | Done `test_route_guards.py` |
| T-23 | Platform admin reads tenant data | `ti_platform` has no grant; provisioning inserts work only in the transaction that created the tenant | Done `test_rls.py`, `test_platform.py` |

### Integrity and repudiation
| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-30 | Audit tampering | Runtime roles have no UPDATE or DELETE; trigger blocks them for the owner too | Partial: a database superuser can still tamper. Off-host log shipping planned for Phase 8 |
| T-31 | Double submission | Idempotency keys bound to user, route and body | Done `test_tenancy.py` |
| T-32 | Lost updates | Version column, 409 on mismatch | Done `test_tenancy.py` |
| T-33 | Spreadsheet formula injection in CSV export | Dangerous leading characters are escaped | Done `test_tenancy.py` |

### Platform and supply chain (B4, B5, B9)
| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-40 | Forged Celery message | JSON serialiser only; private authenticated Redis; tasks take IDs and reload state | Partial: messages are not signed |
| T-41 | Secrets in repository | `.env` ignored, gitleaks in CI, production refuses to start on development secrets | Done `unit/test_config.py`, gitleaks run |
| T-42 | Malicious action or dependency | Actions pinned to commit SHA, lockfiles, audits, minimal workflow permissions | Partial: workflow not yet run on GitHub |
| T-43 | Container breakout | Non-root, read-only filesystem, dropped capabilities | Partial: images not built in the development sandbox |
| T-44 | Request flooding | Nginx limits; per-user API limit; bounded requests in flight, then 503 | Partial: `test_concurrency.py`; limits not tuned for real traffic |

### Field research and uploads (Phase 2)
Tests are in `test_research.py` and `frontend/tests/offline.test.ts`.

| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-50 | Malicious or disguised image | Only JPEG, PNG and WebP; pixel limit read before decoding; re-encoded; original never stored | Done `test_bad_files_are_refused`. Decoding runs in the API process, so a flaw in Pillow would be serious: keep it patched |
| T-51 | Photo reveals a position | Metadata removed on the device and again on the server | Done `test_photo_is_cleaned_and_private` |
| T-52 | Photo read by outsiders | Authorised on every request through the survey; no links that work without a session | Done, same test |
| T-53 | Storage exhausted | Size, count and quota per tenant, counted under a row lock | Done `test_photo_quota_and_usage` |
| T-54 | Lost or stolen device, shared browser | Encrypted store, minimal content, expiry, wiped on sign-out | Partial: an unlocked browser can read unsent drafts (ADR-0014). Native encryption not verified on a device |
| T-55 | Draft sent to the wrong tenant or under another name | Records bound to person and tenant; server compares both with the session | Done `test_draft_is_bound_to_person_and_organisation` |
| T-56 | Someone who left still sends | Membership and permission checked on arrival | Done `test_revoked_marketer_cannot_sync`, `e2e/field.spec.ts` |
| T-57 | Duplicate or replayed submission | ID and revision, advisory lock, content hash | Done `test_parallel_submission_is_accepted_once` |
| T-58 | Marketer approves own survey, or reviewer approves an unseen correction | Refused; the reviewed revision must be named | Done `test_nobody_reviews_their_own_survey`, `test_review_and_correction` |
| T-59 | Price history rewritten | No UPDATE right on recorded values | Done `test_recorded_prices_and_history_cannot_be_rewritten` |
| T-60 | Marketer browses all customers | Only own and assigned ones, 404 otherwise | Done `test_marketer_sees_only_own_and_assigned_customers` |
| T-61 | Invented surveys | Flags, photos, review, activity per marketer | Partial: detection depends on supervisors |
| T-62 | Personal data typed into notes | Told not to in the interface | **Residual risk**: free text cannot be checked reliably |

## 5. Opportunities and AI agents (Phase 3)

| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-70 | Marketers or supervisors learn costs and margins | Separate permissions; parts left out of the dashboard | Done `test_costs_stay_with_people_who_may_see_them` |
| T-71 | Offers or old rankings rewritten | No UPDATE right on their values | Done `test_quotes_are_history`, `test_snapshot_keeps_what_was_ranked` |
| T-72 | Formulas in an exported file | Text starting with a formula character is neutralised | Done `test_export_is_safe_and_audited` |
| T-73 | A person with ranking rights infers a single business from totals | None: a product with one business shows that business's price | **Accepted**: the right covers the organisation's own data |
| A-01 | Direct or indirect prompt injection | The model is assumed to be controlled by what it reads. Authorisation sits in the tool layer, never in the prompt | Done `claims-authority`, `test_planted_instructions_reach_nothing` |
| A-02 | Unauthorised tool execution | Tools run through domain services as the requesting person; list per agent; typed, bounded arguments; rights read again at each call | Done `test_scripted_attack`, `test_tools_follow_the_persons_rights`, `test_rights_taken_away_during_a_run_count_at_once` |
| A-03 | Excessive agency | Reading tools only | Done `test_agents_have_only_reading_tools`, `test_a_run_changes_nothing` |
| A-04 | Cross-tenant leakage | No tool takes a tenant or record ID; references are valid within one request; RLS; no vector index | Done `test_nothing_of_another_tenant_reaches_the_model` |
| A-05 | Exfiltration through output | Sentences with addresses or markup are withheld; the rest is rendered as text; one fixed provider host, no redirects | Partial: the firewall rule for the AI worker is a manual step |
| A-06 | Poisoned records | Approved surveys only; a source for every figure; remarks off by default | Done `test_only_approved_remarks_are_read` |
| A-07 | Denial of wallet | Budget set aside in advance; limits per request, person and month; circuit breaker; two switches | Done `test_parallel_questions_cannot_overspend`, `test_endless_calls_stop`, `test_switches_stop_a_run` |
| A-08 | Agent-to-agent abuse | Agents cannot call each other | Done by absence |
| A-09 | Invented figures | The model refers to figures by reference; sentences with numbers of their own are withheld | Done for English and all digit characters `test_invented_figures_and_addresses_are_withheld`. **Residual**: number words in other languages, misleading wording |
| A-10 | Personal data sent abroad | Names of customers and suppliers are never sent; patterns remove contact details; organisation opts in; server refuses without a recorded review | Partial `test_model_never_sees_names_or_contact_details`. **Residual**: names typed into questions, remarks or product names |
| A-11 | Provider key stolen | Only the AI worker's container holds it; sent in a header; never logged | Done in code `test_gemini_failures`. Container split not run |
| A-12 | Questions read by colleagues | Private to the person; the audit trail records that somebody asked, not what | Done `test_question_is_private_to_the_person` |
| A-13 | Provider or model compromised | Treated as hostile already; platform switch; key revocation in the runbook | Done `test_switches_stop_a_run` |

The adversarial cases are listed in [`security/ai-evals`](../ai-evals/README.md).

## 6. Purchasing, imports and documents (Phase 4)

| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-80 | Somebody orders from a friend and approves it | Who prepared or changed it cannot approve it; approval names the version seen | Done `test_nobody_approves_what_they_prepared`, `test_approval_is_for_the_version_that_was_seen`. **Residual**: two people together |
| T-81 | Order changed after approval | Amendment with snapshot and new approval; no payment or receipt meanwhile | Done `test_amendment_needs_a_new_approval_and_keeps_the_old_order` |
| T-82 | Paid twice or too much | Idempotency key required; total counted under a row lock; no UPDATE right on amounts | Done `test_payments`, `test_parallel_payments_cannot_exceed_the_order`. **Residual**: only what is recorded here is known |
| T-83 | More booked in than ordered | Row lock; extra right and reason | Done `test_parallel_receipts_cannot_exceed_the_order`, `test_over_receipt_needs_right_and_reason` |
| T-84 | Warehouse or sales staff learn prices | Separate right; prices left out of the answer; files of orders closed to them | Done `test_who_receives_sees_no_prices`, `test_who_can_open_what` |
| T-85 | Landed cost shaped to hide a loss or theft | Second person; reason from 2% loss; every version kept; costs only added or voided with a reason | Done `test_nobody_approves_their_own_landed_cost`, `test_landed_cost_end_to_end_by_hand` |
| T-86 | Figures change between looking and submitting | The total seen is sent along and compared | Done, same test |
| T-87 | Harmful PDF | Closed until checked; malware scanner; parser in a limited process; download only | Done `test_malware_is_blocked_and_not_kept`, `test_active_content`. **Residual**: unknown malware; content that only fools the reader |
| T-88 | Scanner fails or is bypassed | An unclear answer keeps the file closed; production refuses PDFs without a scanner | Done `test_unclear_scanner_answers_keep_the_file_closed`, `test_without_a_scanner` |
| T-89 | False invoice or changed bank details | Bank details are not stored, so nothing here can be altered or trusted | **Outside the system**: confirm by a known phone number |
| T-90 | Wrong duty rate taken for official | None shipped; source and dates required; used for estimates only | Done `test_charges_are_estimated_from_own_rates_only` |

## 7. Stock (Phase 5)

| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-100 | The same goods promised or issued twice | Row lock per product; check constraints | Done `test_parallel_reservations_cannot_promise_more_than_there_is`, `test_parallel_adjustments_cannot_take_the_same_goods` |
| T-101 | Theft hidden as damage, loss or "found" | Second person; reason; permanent record | Done `test_nobody_approves_their_own_adjustment`. **Residual**: two people together |
| T-102 | Theft hidden in a count | Books hidden while counting; whoever counted cannot approve | Done `test_a_blind_count_with_movements_meanwhile`, `test_whoever_counted_does_not_decide`. **Residual**: counters who can also open the stock page can look there |
| T-103 | Goods vanish between warehouses | Missing goods stay visible in transit; not written off by whoever sent or received | Done `test_transfer_with_a_shortage`, `test_a_loss_is_approved_by_one_of_the_two_sides` |
| T-104 | History rewritten | No UPDATE or DELETE right on the ledger; reconciliation | Done `test_the_database_keeps_the_rules_too`, `test_the_reconciliation_notices_a_difference`. **Residual**: the schema owner can |
| T-105 | A branch sees or changes the stock of another | Every query limited by the branch of the warehouse | Done `test_a_branch_sees_its_own_warehouse_only` |
| T-106 | Warehouse staff learn costs | Value only with `purchase:read_cost` | Done `test_who_sees_the_value` |
| T-107 | Costing method changed to shift profit | Locked once there is stock; postings hold a shared lock on the setting | Done `test_method_is_fixed_once_there_is_stock` |
| T-108 | Bad goods delivered | Hold bins; only quality staff release | Done `test_goods_on_hold_cannot_leave_before_a_quality_decision` |

## 8. Sales, invoices and payments (Phase 6)

| ID | Threat | Control | Status and evidence |
|---|---|---|---|
| T-120 | The same goods sold twice | Lock per customer, then per product; check constraints | Done `test_two_salespeople_cannot_sell_the_same_goods` |
| T-121 | Friends get special prices or credit | Second person for prices, limits, overdue and stopped customers; limits and prices set by others | Done `test_what_needs_approval_and_by_whom`, `test_every_reason_is_found`. **Residual**: discounts below the set percentage; two people together |
| T-122 | Goods leave unpaid | Checked at dispatch against all that the customer owes; a deposit counts once | Done `test_who_has_no_credit_pays_first`, `test_the_same_deposit_does_not_pay_for_two_orders`, `test_the_credit_limit_holds_against_orders_at_the_same_moment` |
| T-123 | Invoice changed or deleted to hide income | No UPDATE or DELETE right; numbers without gaps; audit trail | Done `test_the_database_itself_refuses_to_change_an_invoice`, `test_invoice_numbers_have_no_gaps`. **Residual**: the schema owner; goods sold without an order |
| T-124 | Invoiced or paid twice | Idempotency key required; only what is not invoiced; each reference once | Done `test_an_invoice_is_posted_once`, `test_the_same_payment_is_recorded_once`. **Residual**: cash has no reference |
| T-125 | Cash kept and hidden by a credit note or reversal | Credit notes need a second person; reversals need a reason and stay visible to the customer on the statement | Partial `test_invoiced_goods_that_come_back_need_a_credit_note`. **Residual**: one person can reverse a payment; compare with the bank (Phase 7) |
| T-126 | Bank details on invoices replaced by a thief's | Own right with second factor; audit trail with old and new text; issued invoices keep theirs | Partial `test_an_invoice_uses_the_tax_of_its_day_and_never_changes`. **Residual**: one person is enough. The owner is not alerted |
| T-127 | Salespeople take the customer list or learn margins | Only own customers; no costs | Done `test_a_salesperson_sees_only_their_customers_and_no_costs` |
| T-128 | Warehouse or driver learns prices | No prices in deliveries, delivery notes or refusals | Done `test_picking`, `test_papers_say_what_they_are`, `test_who_has_no_credit_pays_first` |
| T-129 | Text in a PDF loads files or addresses from the server | Escaped; loading switched off | Done `test_text_in_papers_cannot_do_anything` |
| T-130 | Paper taken for a tax invoice | Box on every invoice and credit note; reminder before issuing; no rates supplied | Done `test_reference_of_the_tax_authority`, `test_no_tax_is_supplied_or_guessed`. **Residual**: users may still rely on it |
| T-131 | Papers reach the wrong person | Made for each request with the rights of the person; no public links | Done, same test as T-127. **Residual**: whoever gets the shared file can pass it on |
| T-132 | Another organisation's documents reached or used | Row-level security, composite keys, checks in every service | Done `test_nothing_of_another_organisation_can_be_reached_or_used` |

## 9. Finance and connections (Phase 7)

| ID | Threat | Control | State |
|---|---|---|---|
| T-140 | Books that do not balance or are changed later | Deferred trigger for equal debit and credit; no update or delete for the application; one entry per record | Done `test_the_database_refuses_entries_that_do_not_balance_or_change`, `test_each_record_is_posted_once_whoever_asks` |
| T-141 | A closed month is changed quietly | Trigger refuses its dates; reopening only the last month, with a reason, audited, special permission | Done `test_months_close_in_order_and_stay_closed`. **Residual**: one person can reopen |
| T-142 | Invented expense, refund or entry takes money out | Second person in service and database; no exception for owners; same bill number of one payee refused | Done `test_journals_need_a_second_person_and_leave_control_accounts_alone`, `test_expenses`, `test_refunds_only_of_money_that_is_free`. **Residual**: two people together; a payment that was made outside and never recorded shows only in the bank statement |
| T-143 | Books differ from stock or invoices without anyone noticing | Control accounts closed to entries by hand; check compares books and records | Done `test_the_books_agree_with_the_records_after_anything` |
| T-144 | Forged payment message settles an invoice | HMAC over time and body, five minutes, constant-time comparison, encrypted secret shown once | Done `test_only_a_fresh_genuine_signature_counts`. **Residual**: whoever has the secret. Close and replace |
| T-145 | Message replayed or sent twice | One row per connection and transaction; the reference is also unique among payments | Done `test_a_repeated_message_counts_once`, `test_the_same_code_entered_by_hand_before_is_not_counted_twice` |
| T-146 | Public address reveals connections or is flooded | Same refusal for all reasons, same work, 600 a minute per address, body limit | Done, same test. Timing not measured |
| T-147 | A connection outlives the rights of its maker | Rights are resolved for every message; otherwise a person decides | Done `test_payments_stop_when_the_person_loses_the_right` |
| T-148 | A sandbox answer taken for a real one | Refused in production; labels; never written as tax reference | Done `test_no_sandbox_in_production`, `test_an_invoice_goes_to_the_sandbox_and_stays_without_a_tax_reference` |
| T-149 | Statement file as an attack: formulas, huge numbers, very long files | Read as text, limits on size, lines and digits; exports escape formulas | Done `test_bad_statements`, `test_export_is_audited_and_safe` |
| T-150 | Financial figures reach people without the right, the model or another organisation | `accounting:read`; own expenses only for others; names of payees hidden from the model; row-level security | Done `test_people_see_their_own_expenses`, `test_finance_assistant_names_nobody_to_the_model`, `test_other_organisations_see_and_use_nothing`, `test_other_organisations_reach_nothing` |

## 10. Platform, leaving and operations (Phase 8)

| ID | Threat | Control | State |
|---|---|---|---|
| T-151 | Platform staff look into an organisation without leave | Request, decision by the organisation, 72 hours at most; database policies refuse an approval by the platform; own request cannot be approved | Done `test_support_needs_leave_and_only_looks`, `test_the_database_does_not_let_the_platform_approve`, `test_a_member_who_is_platform_admin_cannot_let_themselves_in`. **Residual**: whoever administers the database server |
| T-152 | Support changes something or takes data out | GET only; files, exports, PDFs, assistant closed; contacts and exact places hidden; every page recorded | Done, same test and `test_support_sees_no_contacts_and_no_exact_place`. **Residual**: names in notes and reasons; what is seen can be written down |
| T-153 | A stolen session takes all records | Password again, privileged permission with second factor, three a day, mail to who asked, activity log | Done `test_limits_of_the_copy`. **Residual**: malware on the owner's computer |
| T-154 | The copy holds records of another organisation or secrets | Row-level security in the worker, columns left out, test over every table | Done `test_the_copy_holds_everything_and_nothing_of_others` |
| T-155 | Somebody closes an organisation in anger or by mistake | Owners only, name and password, 30 days, mail to all owners, withdrawal; 90 more days | Done `test_closing_waits_and_can_be_withdrawn` |
| T-156 | The software is tricked into erasing | No runtime role can delete ledgers or logs; erasing needs the migration role, a due date and no hold | Done `test_the_running_software_cannot_erase`, `test_erasing_leaves_nothing_and_touches_nobody_else` |
| T-157 | Search for a person becomes a way to spy | Privileged permission, recorded; the words are not in the address or the log | Done `test_finding_a_person_and_giving_a_copy` |
| T-158 | Data of a person given to somebody else | How the identity was checked is required before closing | Partial: depends on people |
| T-159 | Personal data leaks into monitoring | Route templates, SQL with placeholders, kinds of errors only | Done `test_metrics_hold_state_and_refusals_but_nobody`, `test_a_trace_names_the_route_and_no_value`, `test_statements_are_recorded_with_placeholders` |
| T-160 | Backups are read, damaged or useless without anyone noticing | AES-256, reading everything after each backup, trial restore every week, in each place; alerts when late | Done `scripts/test-backup.sh`, drill in containers. **Residual**: same machine until a second place is set |
| T-161 | A defect in the API gives work to the workers | Own Redis user for the queue, unknown to the API; no remote control | Done `test_redis_users` |
| T-162 | A part that was not paid for or was switched off is still used | Permissions removed in one place, also for webhooks and jobs | Done `test_a_part_that_is_off_is_gone_for_everyone_at_once`, `test_payments_wait_while_connections_are_off` |
| T-163 | Monitoring screens reached from outside | Grafana on 127.0.0.1 only, the rest without any port; `/internal` is not proxied | Checked on a throwaway server: ports closed from outside |

## 11. Server and releases (Phase 9)

| ID | Threat | Control | State |
|---|---|---|---|
| T-164 | A changed or foreign image is installed | Digests, signature of our workflow on `main`, one registry; checked on the server, not in the workflow | Done `scripts/test-release.sh` |
| T-165 | The deployment key is stolen | Runs one program without arguments, no shell or forwarding; input allows digests only | Done on a throwaway server, `test-release.sh`. **Residual**: can install an older signed release |
| T-166 | A release damages data | Backup before each change, no release without one; migrations only add; going back to a moment | Done `test-release.sh`, `test-backup.sh`. **Residual**: a wrong migration that nobody notices for weeks |
| T-167 | A container that was taken over attacks the network or sends mail | Firewall: no metadata service, no private networks, only web, name service and the mail port with sign-in | Done on a throwaway server |
| T-168 | Somebody signs in to the server | Keys only, no root, addresses limited, fail2ban, updates by themselves | Done on a throwaway server. **Residual**: people with sudo can do everything |
| T-169 | Whoever writes to `main` releases to everyone | Protected branch, person who approves production | Settings on GitHub, **not made yet** |
| T-170 | The scan or the load test hits production | Scan starts with a fictional account that production does not have; sessions refuse production; runbooks | Done. `data.sql` relies on the person |
| T-172 | Whoever adds a person by hand joins in their place, or claims the address of somebody else | Trail of who made the password; a reset by email gives the account back without the second factor of the other | Done `test_invitations.py`. **Residual**: an owner can act as two people |
| T-171 | The only server is lost | Second place for backups, new server from Ansible | Restore done. **Residual**: no second server, hours without service |

## 12. Assumptions

TLS terminates at Nginx on the host; the host and its administrators are trusted; Redis and PostgreSQL are on a
private network. An independent penetration test is required before commercial launch and has not been done.
