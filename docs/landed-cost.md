# How landed cost is worked out

Formula version 1. The code is `backend/app/domains/imports/costing.py`; `tests/unit/test_costing.py` and
`test_landed_cost_end_to_end_by_hand` check it against figures worked out by hand. Nothing here uses AI.
**An accountant has not reviewed these rules yet.**

## What goes in
- **Goods**: quantity sent x price on the order, less the order's discount in proportion to value, at one exchange rate per currency.
  By default that is the catalogue rate in force on the **day of arrival**. Another rate can be set for the shipment, with a note on its source.
- **Costs**: freight, insurance, duty, levies, clearing, port, transport, bank fees and so on. Each keeps its currency, the rate used,
  its date and the number of the invoice.
- **Estimate, then real cost.** A real cost can settle an estimate; the estimate then no longer counts and both are shown side by side.
- **Taxes you get back** are left out of the cost and shown as money needed.
- **Costs already in the price** (freight under CIF, for example) are refused unless somebody writes why they are charged on top.

## Dividing the costs
Each cost is divided by value, quantity, weight or volume, over all goods or those of one order. Shares are rounded down to the cent;
the cents left over go to the shares that lost most, so the parts always add up exactly. If a weight or volume is missing, the cost is not divided and
the landed cost cannot be submitted.

## Lost and refused goods
| Choice | Effect |
|---|---|
| Spread (default) | Good units carry the whole cost |
| Write off | The share of lost and refused units is a loss; good units keep the cost per unit sent |

If nothing usable arrived, everything is written off. From 2% loss a written reason is needed. That limit is the implementer's choice.

## Example (used in the browser test)
1,000 pieces at KES 20, freight KES 3,000, 80 refused. Total 23,000.
Spread: 23,000 / 920 = KES 25.00 each. Written off: 23,000 / 1,000 = KES 23.00 each and a loss of KES 1,840.

## Approval
1. Everything must be delivered and counted, all estimates settled or voided, all rates known.
2. One person submits. The figures must be those shown on the screen. Costs, receipts and orders are then locked.
3. Somebody else with `landed_cost:approve` decides.
4. Late costs: reopen with a reason, change, submit again. The new approval is an **adjustment**; the old figures stay valid until then and stay on record.

## Duties and taxes
**TradeIntel ships no rates.** The organisation enters each one with HS code, percentage, basis, dates and source, and can only withdraw it.
From these rates the system estimates:
- customs value = goods + the freight and insurance recorded for the shipment, divided by value
- duty and levies "of the customs value" = customs value x rate
- charges "of value, duty and levies" = (customs value + duty and levies of that kind) x rate

Goods without an HS code or duty rate are named, never treated as free of duty. Exemptions, preferences, minimum duties and duty per
unit are not modelled. The real amount comes from the customs entry and is entered by hand.

## Not included
Posting to accounts (Phase 7). How the approved cost reaches the stock is described in [stock costing](stock-costing.md). Credit notes of suppliers for
refused goods are not modelled; a refund is recorded as a payment.
