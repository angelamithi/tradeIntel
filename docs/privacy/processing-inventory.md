# Processing inventory (draft)

A working draft for review by a qualified person. It is not legal advice, and it does not state that TradeIntel complies
with the Data Protection Act 2019. Lawful bases and retention periods are proposals.

## What is stored
| Data | People | Purpose | Where | Seen by | Proposed retention |
|---|---|---|---|---|---|
| Name, email | Staff of tenants, platform staff | Account, contact | `users` | Self, administrators of shared tenants | While active, then anonymise |
| Password hash, MFA secret (encrypted) | Same | Authentication | `users`, `user_mfa` | Nobody through the API | Until changed or closed |
| IP address, browser | Same | Security, session list | `sessions`, audit tables | Self (own sessions). IP in audit is not shown in the interface | Sessions: 30 days after expiry (automatic). Audit: to be decided |
| Invited email | Invitees | Access | `invitations` | Tenant administrators, auditors | To be decided |
| Name or role, phone number | People at customers | Follow-up about products | `contacts` | Those who edit customers | 24 months after the last activity (automatic) |
| Name or role, email, phone number | People at suppliers | Orders and questions about them | `supplier_contacts` | Those who manage suppliers | 24 months after the last order, offer or change (automatic) |
| Location of a business | Sole traders above all | Map of demand | `customers` | Those who see the customer | Exact for 90 days, then about 1 km (automatic) |
| Photos | Possibly people in the picture | Evidence for prices | `attachment_blobs` | Those who see the survey | 12 months; rejected surveys 30 days (automatic) |
| Notes | Whoever is mentioned | Context | `surveys`, `observations`, `followups` | Those who see the survey | To be decided |
| Who recorded and reviewed what | Marketers, supervisors | Quality, supervision | `surveys`, `approval_events` | Supervisors, administrators, auditors | To be decided |
| Questions to the assistant, without recognised contact details | Whoever is mentioned | Answers from own records | `ai_requests` | Only the person who asked | 90 days (automatic) |
| Unsent drafts | People at customers | Work without a connection | Marketer's device | Marketer | Until sent, at most 14 days |
| Files: invoices, customs entries, certificates | Whoever is named in them | Evidence for purchases and imports | `document_blobs` | Those who see the record | To be decided; tax and customs law set minimum periods |
| Notes on reservations, names of staff on movements and counts | Customers if somebody names them; staff | Who the goods are for, who is responsible | `reservations`, `stock_movements`, `stocktakes` | Those who see the stock | As long as the stock records; to be decided |
| Name of who signed for goods | People at customers | Proof of delivery | `deliveries` | Those who see the delivery | As contacts, 24 months after the delivery (automatic); also erased with the contacts of a customer |
| Signed delivery notes and photos | Same; possibly people in the picture | Proof of delivery | `document_blobs` | Same | As photos, 12 months (automatic). **Not erased on request**, because they may be needed as evidence: to be decided |
| Name, tax number and address on invoices; amounts, payment references | Sole traders above all | Invoices and accounts | `customer_terms`, `invoices`, `customer_payments` | Those who see the customer | Not deleted; tax law sets minimum periods, to be decided |
| Names of payees on expenses, texts on refunds and entries | Casual workers, landlords and others who are paid | Accounts | `expenses`, `customer_refunds`, `manual_journals`, `journal_entries` | Those who see the books; authors see their own | Not deleted; tax law sets minimum periods, to be decided |
| Lines of bank and M-Pesa statements. **M-Pesa statements hold names and partly phone numbers of payers** | Customers | Reconciliation | `bank_lines` | Those who may reconcile | Not deleted, to be decided |
| Reported payments: code, amount, what the payer typed. No name or phone number is accepted | Customers | Finding who paid | `payment_notices` | Those who record payments | Not deleted, to be decided |
| Requests about personal data: name, contact, details | Whoever asks | Answering them in time | `privacy_requests` | Those who manage privacy | Name, contact and details 365 days after closing (automatic); number and result stay |
| Copies of all records | Everybody in them | Taking records away | `export_chunks` | Owners and administrators | 7 days (automatic) |
| Name of support staff, reason | Platform staff | Showing who looked | `support_access` | Owners and administrators | Until the organisation is erased |
| Actions and reasons | Staff | Accountability | `audit_events` | Tenant administrators, auditors | To be decided; statutory needs apply |

The reasons for these choices are in [ADR-0015](../adr/0015-field-data-privacy.md) and [ADR-0019](../adr/0019-supplier-contacts.md). Payments to suppliers are stored with amount and
bank reference, without account numbers. **Contacts at suppliers abroad may also be protected by the law of their country.**

## AI provider
**Nothing is sent today**: the sandbox runs on the server. If Gemini is switched on ([ADR-0018](../adr/0018-ai-gateway.md)), the
provider receives the question, product names, prices, costs and survey totals, and buyers' remarks if the organisation chose
that. It does not receive names of customers, suppliers, staff or contacts, or locations and photos. A name that somebody types
into a question or remark can still get through.

## Roles (to confirm)
Tenants are probably controllers for their business contacts, with TradeIntel as processor. TradeIntel is probably
controller for account, security and billing data.

## Open questions for the reviewer
1. Registration with the ODPC, and whether a DPIA is required. GPS, marketer monitoring and AI in Phases 2 and 3 suggest one.
2. Lawful basis for each row. Consent should not be assumed.
3. Retention of audit data against erasure requests. The audit tables are append-only, so erasure means anonymising
   `users`; the trail keeps only the person's ID and IP address.
4. Cross-border transfers: hosting, email, GitHub, backups and later Gemini.
5. Breach notification: a [draft of the procedure](../runbooks/incident-response.md) exists; people and periods have to be confirmed.
6. Days between closing and erasing an organisation (90), and backups that keep erased data for five more weeks.

## Built in
Minimal fields, tenant isolation, no personal data in URLs, log redaction, audited exports, no analytics or third-party
scripts, fonts served locally.

## Requests of people (Phase 8)
Settings, Privacy. Days to answer, counted from the day it was received: access 7, correction, erasure and objection 14, data to take along 30. They follow the Data Protection (General)
Regulations 2021 **as understood by the implementer from secondary sources; a lawyer has to confirm them.** The search covers customers, people there, suppliers, deliveries, invoice details and earlier
requests. **It does not cover** notes of visits, photos, files, expenses, bank statements or the texts of the activity log. Those have to be looked through by a person.

## Not built
Retention of audit data and of notes. Both need a decision. Copies of the data of staff as one file.

## Before the field pilot
1. Review of this document and ADR-0015 by a qualified person.
2. The text of the privacy notice in English and Kiswahili. It is entered under Settings, Privacy and then shown in the survey, also without a connection. **The texts in the demonstration
   data are drafts of the implementer.** Real organisations start without one.
3. A decision on registration and a DPIA, because marketers' work is monitored and locations are collected.
