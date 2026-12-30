# Security operations

Single procedures. What to do first in an incident: [incident-response](incident-response.md). Alerts: [monitoring](monitoring.md).

## Sign one person out everywhere
They can do it under Your account. An operator can ask them to reset their password, which ends every session.

## Remove a member at once
People, Manage, Suspend. It takes effect on the next request.

## Block a tenant at once
Platform console, organisation, Suspend. Members lose access on their next request and queued mail is dropped.

## Sign everyone out (suspected session store compromise)
1. Console, Incidents, "Sign everyone out". For one organisation: its page, "Sign everyone out".
2. If Redis itself may have been read: change `REDIS_STATE_PASSWORD` and `REDIS_QUEUE_PASSWORD`, restart Redis with an empty data volume, then API, workers and beat. The queue is rebuilt from the outbox.

## Create the first platform administrator
Run where `TI_MIGRATION_DATABASE_URL` is available, never in the API container:
`python -m app.cli create-platform-admin <email> "<name>"`. It asks for the password. They must enable MFA before the
console opens. To revoke: delete the row in `platform_admins` as `ti_owner`; it applies to the next request. Support access that an organisation
gave them is separate: also run `UPDATE support_access SET status = 'ended', ended_at = now() WHERE user_id = '...' AND status = 'approved'` as `ti_platform`.

## Rotate the encryption key
1. Put a new Fernet key first in `TI_ENCRYPTION_KEYS`, keep the old one after it, restart.
2. Run `python -m app.cli reencrypt-secrets`. It covers second factors and payment connections, and says how many it wrote.
3. Remove the old key and restart.

## Someone lost phone and recovery codes
Verify who they are through a known phone number or in person, not by the email that asks. Then run
`python -m app.cli reset-mfa <email>`. It signs them out everywhere and is recorded. Tenant administrators cannot do this,
because the account may belong to other tenants too.

## Somebody asks to have their details deleted
Settings, Privacy: write the request down, so that the day to answer is not missed. "Find a person" shows where they are. Then: Customers, open the customer, Erase personal details. Copies stay in backups until those expire.

## Rotate a database password
`ALTER ROLE ti_app PASSWORD '...'` as a superuser, update the environment, restart PgBouncer, API and workers.
For Redis change the password in `.env` and restart that Redis, API, workers and beat.

## Dead outbox events
Console, Health, "Events that were given up". Fix the cause, then "Try again".

## Malware scanner for documents
Staging and production refuse PDF files until a scanner is configured. With Compose: set `TI_CLAMAV_ADDRESS=clamav:3310` in `.env` and start
with `docker compose --profile scan up -d`. The first start downloads signatures, which takes some minutes and about 1.5 GB of memory. **This
container has not been run yet**; the scanner code was tried against a locally installed ClamAV.

Files stay on "Being checked": the worker or the scanner is down. Start it; waiting checks repeat by themselves until they are dead events (above).

Files marked "Not scanned for viruses" were added while no scanner was set. They are not checked again. Remove and add them if needed.

## A supplier says that the bank details changed
Treat it as fraud until confirmed by calling a number you already had. TradeIntel stores no bank details.

## Bank details on invoices look wrong
1. Under Activity, look for "Invoice settings changed". It shows the old and the new text, who changed it and when.
2. Correct them under Settings. Suspend that person if it was not a mistake.
3. Invoices issued in between keep the wrong details. List them by date, tell those customers by telephone, and issue credit notes and new invoices.

## An invoice was wrong or issued twice
Never correct it in the database. Request a credit note for all of it, let somebody else approve it, and correct it in eTIMS as well.

## The stock check reports a problem
"Do the books add up?" under Stock, Movements compares the ledger with the totals. A difference is a defect in the software or a change made directly in the
database, never a counting mistake.
1. Stop booking the products named. Do not correct them with an adjustment: that would hide the cause.
2. Keep the answer of `/api/v1/stock/reconciliation` and the time. Look in the database log for direct changes.
3. The ledger is the record. After the cause is known, totals are rebuilt from it by a migration that is reviewed and tested on a copy.
