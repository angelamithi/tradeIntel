# Sales, invoices and payments

For users and accountants. **Not reviewed by an accountant or a lawyer.** Points marked * need their confirmation.

## What TradeIntel is not
- **It is not connected to KRA eTIMS** or any other tax authority. An invoice from here is a commercial document. It says so in a box, and the person who issues
  it is reminded. The tax invoice has to be issued in eTIMS as well*. Its number can be typed in; TradeIntel neither sends nor checks it. Since Phase 7 a sandbox shows how sending would work, see [the runbook](runbooks/connections.md).
- **It supplies no tax rates.** Each organisation enters its own, with a source and a date. If a rate is missing, nothing can be quoted or invoiced: it is never taken as zero.
- It moves no money. Payments are records of money that arrived.

What the Kenyan rules on electronic tax invoices ask for on an invoice, according to
[EY's summary of the 2024 regulations](https://www.ey.com/en_gl/technical/tax-alerts/kenya-gazettes-tax-procedures-electronic-tax-invoice-regulations-2024), compared with ours:

| Asked for | On our invoice |
|---|---|
| Seller's PIN, date, serial number, description, quantity, unit, rate, tax and total | Yes, as entered by the organisation |
| Buyer's PIN, if the buyer claims the tax | If entered in the payment terms of the customer |
| Time of issue | Stored, not printed |
| KRA item code, system and invoice identifiers, QR code | **No**. They come from eTIMS |

KRA may ask for more, and rules change. A credit note has to name the invoice it corrects; ours does.

## Prices
- A price list is either with or before tax, and that is fixed. One list is the standard; a customer can have another.
- A price counts from its date. Of two with the same date, the later entry counts. Old prices stay on record.
- A line is worked out as `quantity x price x (1 - discount)`, rounded to the cent. Then the tax: `amount x rate` before tax, or `amount x rate / (100 + rate)` when the price
  includes it, rounded again. A document is the sum of its lines, so rounding per line* can differ by cents from rounding the total.

Example, invented rate of 10%: 3 x 100 less 5% is 285.00, tax 28.50, total 313.50.

## Quotation to order
Draft → sent (its lines are fixed) → ordered, declined or cancelled. "Sent" is a mark: TradeIntel sends nothing by itself. An expired quotation cannot be ordered.

An order is confirmed at once unless one of these applies. Then somebody else with the right `sale:approve` has to approve it:

| Reason | When |
|---|---|
| Discount | The price is lower than the list allows, counting lower prices and discounts together |
| Price | The product is not on the customer's list in that unit |
| Credit limit | What the customer owes, has received, has on order and orders now is more than the limit |
| Overdue | An invoice is past its date |
| Stopped | Deliveries to the customer are stopped |

**Customers without payment days pay first.** Their orders need no approval, but the goods cannot leave until payments cover them, or somebody else allows it with a reason.

A confirmed order reserves what is free. The rest is missing (a backorder): "Check stock again" or the next picking reserves goods that arrived since.

## Delivery
Picking → packed → sent off → arrived. Goods leave the stock when they are sent off, at the cost of the chosen [method](stock-costing.md). An order can go in several parts.
What will not come any more is closed with a reason. The delivery note shows no prices.

## Invoice
- Covers everything that left for the order and was not invoiced yet. Nothing can be invoiced before it leaves*; for advance payments there is the pro forma, which says that it is not an invoice.
- Uses the prices of the order and **the tax rate of the day of the invoice***. If the total changed since it was looked at, it is refused.
- Numbers run without gaps per year and organisation, `INV-2026-0001`. The letters can be changed; the count goes on.
- Never changed or deleted. The database itself refuses it. Seller, buyer and rates are kept as they were on that day.
- Payments that are not used yet are used at once, the oldest first.

## Credit note
Corrects an invoice by quantity or by a lower price. Somebody else approves it; only then does it get its number and count. What is credited can never exceed the line, also while it waits.
If the invoice was already paid, the money goes back to the customer's account, taken from the latest payment first.

## Goods that come back
They go on hold at the cost they left with, and are sold again only after a quality decision. What was not invoiced yet is simply not invoiced. For the rest the order shows
"credit note missing". Replacing goods needs a new order.

## Payments
Cash, M-Pesa, bank, cheque or other. Each reference counts once per method, so the same M-Pesa code cannot be entered twice. A payment settles the oldest invoices unless others
are chosen; the rest stays on account. A wrong payment is reversed with a reason and entered again.

## Figures
- **Net sales** = invoices less credit notes, without tax, by the date of each document.
- **Gross profit** = net sales - cost of invoiced goods + cost of invoiced goods that came back. Costs that become known later, such as a late landed cost, are in the stock
  movements but not here*; Phase 7 posts them.
- **Owed** = invoices less payments and credit notes, by days after the due date.

## Not built
Prices in other currencies, commission, delivery routes, real connections to M-Pesa, banks and eTIMS. Refunds are in [accounting.md](accounting.md).
