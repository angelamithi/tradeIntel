# The books

**Not reviewed by an accountant.** Accounts, mapping and rounding below are the implementer's proposal. Go through them with an accountant before relying on a report.

## How entries come about
Purchases, stock, sales and payments stay the source. `accounting/posting.py` reads what has no entry yet and adds one entry for each record: every minute in the worker, with *Post now*, and before a month is closed. A record is posted once, whoever asks and however often. A failure in the books never stops a sale or a delivery.

- **Starting the books posts everything recorded before.** Opening money, loans and capital are entered by hand.
- A record that cannot be posted, such as goods in a currency without a rate for that day, is named on the page and holds back closing the month. Everything else goes on.
- Entries are never changed or deleted. A cancelled record adds the opposite of its entry on the day of the cancellation.
- The database itself refuses an entry whose debit and credit differ, and one with a date in a closed month.

## What is posted
All amounts in the base currency, rounded to cents half up. Dr = debit, Cr = credit. *Clearing* is "Goods received, cost not settled".

| Record | Entry | Date |
|---|---|---|
| Goods into stock | Dr stock, Cr clearing | Receipt |
| Accepted goods | Dr clearing, Cr owed to suppliers. Price of the order less its discount, at the rate of that day. Refused goods are not owed | Receipt |
| Order approved again with other prices, goods already here | Dr or Cr purchase differences, against owed to suppliers | Approval |
| Payment to a supplier | Dr owed to suppliers, Cr money | Payment |
| Credit note of a supplier | Dr owed to suppliers, Cr purchase differences. The value of the stock stays | Credit note |
| Order paid in full in its own currency | What is left in ours goes to exchange differences | Last payment |
| Real cost of a shipment | Dr clearing, or tax to claim back if marked recoverable. Cr owed for costs. Estimates are not posted | Cost |
| Landed cost approved | Stock and cost of goods already sold are corrected against clearing. What remains in clearing goes to losses (written off) and purchase differences | Approval |
| Goods sent | Dr goods sent, not invoiced. Cr stock | Dispatch |
| Invoice | Dr owed by customers. Cr sales and sales tax. Dr cost of goods sold, Cr goods sent, not invoiced | Invoice |
| Goods come back | Dr stock, Cr goods sent, not invoiced. If they were invoiced also Dr goods sent, not invoiced, Cr cost of goods sold | Return |
| Credit note | Dr credit notes to customers and sales tax, Cr owed by customers | Credit note |
| Payment of a customer | Dr money, Cr paid in advance by customers | Payment |
| Payment used for an invoice | Dr paid in advance, Cr owed by customers | That day |
| Money paid back | Dr paid in advance, Cr money | Payment |
| Loss, damage, count, use by ourselves, opening stock | Stock against losses, own use or opening balances | Movement |
| Expense | Dr the chosen account and tax to claim back, Cr owed for costs | Bill |
| Payment of an expense or shipment cost | Dr owed for costs, Cr money, rest to exchange differences | Payment |

A date in a closed month becomes the first open day. The entry keeps the date of the record next to it.

## Second person
Whoever enters an expense, a refund or an entry by hand cannot approve it, owners included. Entries by hand cannot touch accounts that follow other records, such as stock or owed by customers.

## Months
Closed in order, once they are over, with nothing waiting for a rate or an approval. Only the month closed last can be opened again, with a reason that stays on record.

## Reports
Profit and loss with the period before (whole months are compared with as many whole months), also by branch; balance sheet; cash flow by the direct method; trial balance; ledger of each account; tax charged and to claim; what is owed; the journal as CSV. All read the same lines, so they agree.

- Result of the year is worked out, no closing entry is made. The year starts in the month chosen at the start.
- Orders paid before the goods arrive are shown as something owned, not as a smaller debt.
- *Check of the books* adds up stock, invoices, payments and orders again and compares them with the accounts.
- The tax report lists figures for a return. It files nothing.

## Known limits
- Money in another currency is kept in the base currency. Accounts held in dollars are not modelled, and open debts are not revalued at the end of a month.
- Wear of equipment, wages and prepaid costs are entered by hand. No budgets, no cost centres below the branch.
- Tax on advance payments, withholding tax and reverse charge are not modelled.
- A supplier's credit note does not lower the value of goods still in stock.
- "Owed since" is the day of the receipt or cost: only expenses have a due date.

## Bank statements
A CSV file with columns that the person assigns. Lines already known are recognised by content and place among equal ones, so overlapping files are safe. A line is matched by itself only if reference and amount are the same and unique on both sides. Everything else is a suggestion (same amount, within five days) or chosen by a person; the amounts must be equal to the cent. Charges that only the bank knows are entered as an expense and matched afterwards. The page explains the difference between both balances. A statement never changes the books.
