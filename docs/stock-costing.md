# How stock is costed

Each organisation chooses under **Settings, How stock is costed**. The choice is locked from the first goods in stock on.
The code is `backend/app/domains/inventory/valuation.py` and `ledger.py`. **An accountant has not reviewed these rules yet.**

| Method | Rule |
|---|---|
| First in, first out (default) | The oldest goods are issued first, at their own landed cost |
| Weighted average | All units of a product on hand cost the same. The average changes with every delivery |

## Example (used in tests)
100 pieces arrive at KES 20, later 100 at KES 26. 150 are used.

| | Cost of the goods that left | 50 pieces left are worth |
|---|---|---|
| FIFO | 100 x 20 + 50 x 26 = **3,300** | 50 x 26 = 1,300 |
| Weighted average | 150 x 23 = **3,450** | 50 x 23 = 1,150 |

Both add up to the 4,600 paid. When costs rise, FIFO shows more profit now and a higher stock value; when they fall, the opposite.
Costs are rounded to the cent when goods leave. The rest stays with the stock, so nothing is lost or invented.

## What a batch costs
| Goods | Cost | Shown as |
|---|---|---|
| Bought without a shipment | Price on the order less its discount, at the rate of the day they arrived | Final |
| From a shipment | The same, until the landed cost is approved | Provisional |
| From a shipment with approved landed cost | Their share of the landed cost, by accepted quantity | Final |
| No exchange rate for that day | Zero, until the rate is entered and somebody with `landed_cost:approve` presses the button | No exchange rate |
| Opening stock | What was entered and approved | Final |

Refused goods never enter the stock. **Provisional costs and zeros are part of the stock value**; the overview says how many there are.

## Late costs (assumption, for the accountant)
A landed cost approved or adjusted after some goods have left is split **by quantity**. 100 pieces, 40 gone, KES 1,000 more: 600 goes to the stock,
400 is recorded as cost of the goods that left (`expense` in the ledger; Phase 7 posts it to the accounts).

- FIFO: "left" is what remains of that batch in the cost calculation.
- Weighted average: nobody knows whose goods are left. As long as at least as many are on hand as arrived in the batch, all of it goes to the stock.

## Finds and losses
Goods found are valued like the stock on hand, or like their batch if there is none. Losses leave at the cost of the method.
Goods that were damaged but are still here should lie on hold; writing them down to a lower value is not supported.
