# ADR-0025: Invoices that cannot change, taxes that are never supplied

- Status: Accepted by the implementer. **Needs the accountant**
- Date: 2026-12-29

## Decision
- An invoice is a copy, not a view: seller, buyer, descriptions, prices, rates and costs are stored when it is issued. The application's database role has no right to change anything but
  what was paid and credited, and the number of the tax authority.
- Corrections are credit notes with a second person. There are no debit notes; a price that was too low needs a new order.
- Numbers come from a counter in the same transaction, so a failed attempt leaves no gap. Credit notes get theirs on approval, for the same reason.
- An invoice follows the goods. The pro forma is a separate paper with its own title and warning.
- Tax rates are entered with source and date. A missing code or rate stops the work.
- **Without eTIMS an invoice is not called a tax invoice.** Every invoice and credit note states whether a reference of the authority was entered. An adapter (Phase 7) will fill the same field.

## Consequences
- Until Phase 7, Kenyan sellers issue each invoice twice: here and in eTIMS. The two numbers are linked by hand.
- The rate of the day of the invoice counts, not that of the order. The accountant should confirm which date the law means.
