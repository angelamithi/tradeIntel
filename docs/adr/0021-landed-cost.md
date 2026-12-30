# ADR-0021: Landed cost by versions, without shipped duty rates

- Status: Accepted for the design. **The accounting choices need an accountant**
- Date: 2026-12-28

## Decision
- A pure function works out the cost ([rules](../landed-cost.md)). An approved result is stored with every line, cost, rate and the formula version, and is never changed.
  A correction is a new version.
- Exchange rates are copied into each cost and landed cost. A later change in the catalogue changes nothing that was recorded.
- No duty or tax rates are supplied. No free, machine-readable and maintained source for Kenyan rates was agreed, and a wrong built-in rate would look official.
  Each organisation enters its own, with source and dates. They feed estimates only.

## Questions for the accountant
1. Is the rate on the day of arrival right for goods, or that of the invoice, the customs entry or the payment? Deposits paid earlier are not treated separately.
2. Spread or write off: which losses are normal? The limit of 2% that asks for a reason is a guess.
3. Which taxes are recoverable for the organisation?

## Alternatives
Taking rates from a tariff feed or document is possible later; `charge_rates` already has code, dates and source.
