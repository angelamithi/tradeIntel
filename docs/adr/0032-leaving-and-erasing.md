# ADR-0032: Taking records away, closing and erasing

- Status: Accepted
- Date: 2026-12-29

## Decision
- **Copy.** Owners and administrators can take everything as one ZIP: each table as JSON and CSV, photos, files, a list with checksums. The password is asked again, three times a day at most, kept for 7 days. Also while suspended or closed.
- The copy is written in one snapshot by a worker of its own, in pieces of 1 MB in PostgreSQL. A test compares its tables with the database, so a new table is in it or has a reason not to be.
- **Closing.** An owner asks, all owners get a mail, and 30 days later it closes. Until then anybody who may close can withdraw. The platform can close too.
- **Erasing** is possible 90 days after closing, unless it is on hold. It is a command of an operator with the migration role: `python -m app.cli erase-tenant <short name>`. No role of the running software can delete a journal, an invoice or an activity log, and that stays so.
- What stays: plan, charges and the fact that it was erased, without name. Accounts of people who work nowhere else are emptied.

## Consequences
- Erasing needs a policy on every tenant table for `ti_owner`. A schema test asks for it.
- Copies in backups go when those expire, after about five weeks. After a restore the erasures since then have to be repeated: [runbook](../runbooks/leaving.md).
- Days are settings (`TI_CLOSING_DAYS`, `TI_ERASING_DAYS`). **Tax law asks sellers to keep books for years.** The screen says that the copy has to be taken first; whether 90 days are right is a question for a lawyer.
