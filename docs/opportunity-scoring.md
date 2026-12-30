# How opportunities are scored

Formula version 1. The code is `backend/app/domains/opportunities/scoring.py`; `tests/unit/test_scoring.py` checks it
against figures worked out by hand. Nothing here uses AI.

## What goes in
- **Approved surveys only**, current versions, visits within the chosen period, of catalogue products.
- **One voice per business.** Only the latest answer of a business counts, so a shop that is visited often weighs no more.
- **Price without tax.** Prices recorded as "tax included" are divided by one plus the tax rate the organisation enters.
  Without a rate, and for prices whose tax basis is unknown, the price is left out and the product is marked.
- **Retail and wholesale are never mixed.** The level with more businesses is used, wholesale on a tie.
- **Cost** is the cheapest open offer of an active supplier with all costs entered, at the latest exchange rate, that is not
  known to miss the specification. An offer with an unknown part has no total.
- **Competition and handling** are judgements by a person.

## Points, 0 to 100, higher is better
| Part | Default weight | Points |
|---|---|---|
| Demand | 25 | Monthly demand in money, as a share of the largest in the list |
| Gross margin | 25 | (price - cost) / price. 50% or more gives 100 |
| Willingness | 15 | Average answer: 1 gives 0, 5 gives 100 |
| Purchase frequency | 10 | Daily 100, weekly 85, every two weeks 70, monthly 50, quarterly 25, rarely 0; averaged |
| Competition | 10 | Very weak 100, very strong 0 |
| Capital efficiency | 10 | Monthly gross profit as a share of the capital tied up, base scenario. 30% gives 100 |
| Shipping and storage | 5 | Very easy 100, very difficult 0 |

**Unknown parts are not filled in.** They count as 0 in the score. The screen also shows the score if every unknown part were
perfect, and which parts are missing. A product therefore never ranks high because little is known.

Demand is relative to the other products in the list, so a filter can change the score.

## Confidence
Low with fewer than 5 businesses, a last visit over 90 days ago, or prices whose middle half spreads over more than 50% of the
median. High from 15 businesses. Medium in between.

## Scenarios
Units = surveyed demand x assumed share. Capital = the larger of one minimum order and the units sold during delivery and
stock days, times cost. Break-even = fixed costs / profit per unit. The starting shares (5, 10 and 20%) are **placeholders, not
market data**, and the screen says so until the organisation saves its own.

Not included: receivables, supplier deposits and credit, recoverable VAT, operating costs other than the fixed costs entered.
They follow with purchasing and finance (Phases 4 and 7).

## Limits to keep in mind
The thresholds (50% margin, 30% monthly return, 5 and 15 businesses) are the implementer's choices for the owner to review.
Survey answers are what buyers say. They are not orders, and the people asked are not a random sample.
