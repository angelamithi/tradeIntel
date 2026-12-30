# What to buy next

Arithmetic on recorded figures, no forecast and no AI. Code: `inventory/replenishment.py`. A change needs new hand-worked tests.

| Figure | How |
|---|---|
| A day | Goods sent to customers less returns, over the last 30 to 365 days (90 by default), or since the first movement if that is shorter |
| There is | All stock of the organisation, also on hold and on the way, plus open purchase orders, less what customers ordered and did not get |
| Delivery takes | Median days from approval to the first receipt over two years. Without any: the days in the cheapest valid offer |
| Lasts | There is / a day |
| Buy now | If it lasts no longer than the delivery and 14 days to spare |
| How much | A day x (delivery + spare + 30 more days) less what there is, at least the minimum of the offer, rounded up to whole packs |

Nothing is suggested with less than 14 days of history or without a known delivery time. Below 60 days or five deliveries the figure is marked "few sales".

**It does not know** seasons, promotions, a customer who leaves, days on which the shelf was empty (demand is then too low), or the money available. A person decides: the button creates an ordinary request, which somebody else approves.
