# When something happens

A plan for the first hours. **It has not been practised, and the legal parts need a lawyer.** Names and numbers of the people below have to be filled in before the pilot.

| Role | Who | Reach |
|---|---|---|
| Leads and decides | to be named | |
| Works on the system | to be named | |
| Talks to customers and authorities | to be named | |

## First
1. Write down the time and what you saw. Go on writing: times, commands, decisions.
2. Limit it. Suspend an organisation or person, stop a feature (console, Incidents), sign everyone out. Prefer the smallest step that works.
3. Keep evidence before you repair: `docker compose logs --no-color > incident.log`, the rows of the activity logs, a copy of the database volume. Restarting removes less than it seems: activity logs cannot be changed, not even by the software.
4. Tell the organisations concerned through the console or by telephone. Say what is known and when you will write again.

## Personal data
If personal data may have reached somebody who should not have it:
- Kenyan law asks the controller to tell the Data Commissioner within 72 hours of becoming aware, and the people concerned within a reasonable time. A processor tells the controller within 48 hours. *As understood by the implementer; have it confirmed.* TradeIntel is probably processor for its customers' contacts, so **they** have to be told quickly.
- Needed for the notice: what happened and when, which people and how many, which data, what was done, whom to ask.
- `audit_events` shows who opened, exported or changed what. `tenant_export.downloaded` and `support.viewed` are the first places to look.

## Sign-in
Many failures from few addresses: block them at Nginx. Many addresses against one account: the account is limited by itself; call the person and make sure that a second factor is on. A sign-in that the person does not know: end their sessions, reset the password, look at what they did since.

## Stolen session
A refresh token was used twice. The session was ended by itself. Call the person: was it their second tab, or did somebody have access to the device? If unsure, sign them out everywhere.

## Refusals
Loki or the activity log shows who and which pages. A menu that offers too much is harmless. Many different pages or IDs from one account are not: suspend it and ask.
- **Trying to give rights** (`exceeds_own_permissions`, `self_change`, `self_approval`): the attempt failed. Ask the person, then look at which roles they manage.
- **Outsiders** (`not_a_member`, `not_platform_admin`): somebody who was removed and kept a page open, or somebody who tries names of organisations. More than one organisation: suspend the account.

## File
A harmful file was blocked and never opened. The activity log says who uploaded it. Their computer may be infected.

## Leaked secret
| What | Do |
|---|---|
| Encryption key | [Rotate it](security-operations.md#rotate-the-encryption-key), then replace every payment connection |
| Password of a database or Redis user | [Rotate it](security-operations.md#rotate-a-database-password) |
| Backup password | New repository with a new password, delete the old one. Treat all data as seen |
| Key of the AI provider | Switch the assistant off, replace the key at the provider |

## After
Within a week: what happened, why was it possible, why was it noticed when it was, what changes. No blame. Add a test or an alert for it.
