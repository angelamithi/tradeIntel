# ADR-0015: Contact details and retention

- Status: Delegated by the owner on 2026-12-28. Defaults chosen by the implementer; a qualified person must review them before the pilot
- Date: 2026-12-28

## Context
Surveys touch personal data: who to call, where a small business is, and photos. The Data Protection Act 2019 expects minimal data and limited retention. The owner asked for suitable terms to be chosen.

## Decision
**Collected:** business name, type, town, area, landmark. For follow-up only: a name or role, and one phone number, for at most three people. No email, ID number, birth date or free-text field for personal data; unknown fields are refused.
**Condition:** a contact is stored only after the marketer confirms that the person was told who keeps the details, why, and that they can ask for deletion. A location is stored only if the business agreed, and only on a tap. Marketers' own movements are never recorded.
**Who sees contacts:** people who work with customers. Auditors and accountants see the business without its people.

| Data | Kept for | Then | A tenant may choose |
|---|---|---|---|
| Contacts | 24 months after the last activity | deleted | 1 to 36 months |
| Exact location | 90 days | rounded to about 1 km | 1 to 180 days |
| Photos | 12 months | deleted | 1 to 24 months |
| Photos of rejected surveys | 30 days after rejection | deleted | 1 to 180 days |
| Unsent drafts on a device | 14 days | deleted | fixed |
| Prices and businesses | no limit | | not personal data by themselves, but a sole trader's business name can be |

## Consequences
24 months covers two yearly buying cycles, so a buyer can still be called about last season. Photos lose their value once prices are approved, but support questions within a year. A daily job applies the periods and records the numbers in the audit trail. An administrator can erase the people and location of a customer at once when somebody asks. Copies in backups disappear only when the backup expires.

## Alternatives considered
No retention limit: simpler, but hard to justify. Consent as the only basis: fragile, because it can be withdrawn and is hard to prove; the notice works with other lawful bases too.
