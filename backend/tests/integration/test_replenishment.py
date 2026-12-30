"""What to buy next. The figures are worked out by hand."""

from datetime import timedelta
from decimal import Decimal as D

import pytest

from app.domains.inventory.replenishment import plan
from tests.integration.test_purchasing import TODAY
from tests.integration.test_sales import Shop, sql


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        # 2 a day, 100 there: lasts 50 days. 20 to arrive and 14 to spare leaves 16 days to wait.
        ((2, 100, 20, 14, 30, 1, 0), (0, 50, 16)),
        # 60 there: 30 days. Needed for 64 days 128, less 60 is 68.
        ((2, 60, 20, 14, 30, 1, 0), (68, 30, 0)),
        ((2, 60, 20, 14, 30, 50, 0), (100, 30, 0)),  # Whole packs of 50
        ((2, 60, 20, 14, 30, 50, 120), (150, 30, 0)),  # The supplier wants at least 120
        ((2, -10, 20, 14, 30, 1, 0), (138, 0, 0)),  # Ten more are promised than there are
        ((D("0.5"), 17, 20, 14, 30, 1, 0), (15, 34, 0)),  # Exactly the day: buy now
        ((D("0.5"), D("17.5"), 20, 14, 30, 1, 0), (0, 35, 1)),
    ],
)
def test_plan(args, expected):
    rate, position, lead, safety, cover, step, minimum = args
    p = plan(D(rate), D(position), lead, safety, cover, D(step), D(minimum))
    assert (p.suggested, p.lasts_days, p.order_by_in) == expected


def rows(s, api=None, **params):
    return s.ok((api or s.owner).get("/stock/replenishment", params=params))


def history(s, days):
    """The past cannot be entered, so the test moves what was recorded."""
    sql(
        s,
        f"UPDATE stock_movements SET created_at = created_at - interval '{days} days' WHERE kind = 'receipt'",
    )


def test_a_suggestion_by_hand():
    s = Shop(stock=((100, 40),))
    s.terms()
    r = rows(s)[0]
    assert (r["reason"], r["suggested"]) == ("no_sales", None)
    _, delivery, _ = s.sold("30")
    s.back(delivery, 3)
    assert rows(s)[0]["reason"] == "short_history"
    history(s, 200)
    sql(s, "UPDATE purchase_orders SET approved_at = approved_at - interval '10 days' WHERE true")
    r = rows(s)[0]
    # 27 in 90 days are 0.3 a day; 70 left (the 3 are on hold but here): 73 last 243 days.
    assert (D(r["sold"]), D(r["per_day"]), r["sales"], r["history_days"]) == (27, D("0.3"), 1, 90)
    assert (D(r["in_stock"]), r["lasts_days"], r["reason"], r["is_reliable"]) == (73, 243, "enough", False)
    # Ordered ten days before it came
    assert (r["lead_days"], r["lead_source"]) == (10, "orders")
    assert r["order_by"] == (TODAY + timedelta(days=243 - 10 - 14)).isoformat()
    s.confirmed("70")  # Promised, not sent: 3 are free, which last 10 days
    r = rows(s)[0]
    assert (D(r["promised"]), r["lasts_days"], r["reason"]) == (70, 10, "buy")
    # 0.3 x (10 + 14 + 30) = 16.2 less 3 = 13.2, so 14
    assert D(r["suggested"]) == 14 and r["order_by"] == TODAY.isoformat()
    s.approved(items=[s.line(quantity="50")])  # On its way
    r = rows(s)[0]
    assert (D(r["on_order"]), r["reason"]) == (50, "enough")


def test_the_offer_gives_lead_time_packs_price_and_supplier():
    s = Shop(stock=((100, 40),))
    s.terms()
    s.sold("90")
    history(s, 200)
    sql(s, "UPDATE purchase_orders SET approved_at = approved_at - interval '3 years' WHERE true")
    assert rows(s)[0]["reason"] == "no_lead_time"
    s.quote_of_supplier = s.ok(
        s.buyer.post(
            "/supplier-quotes",
            {
                "supplier_id": s.vendor["id"], "variant_id": s.variant["id"], "quoted_on": TODAY.isoformat(),
                "valid_until": (TODAY + timedelta(days=30)).isoformat(), "currency": "KES", "unit_code": "carton",
                "unit_price": "8000", "minimum_order": "1", "incoterm": "EXW", "named_place": "Nairobi",
                "lead_time_days": 21, "payment_terms": "cash", "extra_cost_per_unit": "2",
            },
        ),
        201,
    )  # fmt: skip
    r = rows(s)[0]
    # 1 a day, 10 left. 21 + 14 + 30 days need 65, less 10 is 55: one carton of 200 at 40 + 2.
    assert (D(r["suggested"]), r["lead_days"], r["lead_source"]) == (200, 21, "offer")
    assert (r["supplier_name"], D(r["unit_cost"]), D(r["order_cost"])) == ("Zawadi Imports", 42, 8400)
    hidden = rows(s, s.rep)[0]
    assert D(hidden["suggested"]) == 200
    assert (hidden["supplier_name"], hidden["unit_cost"], hidden["order_cost"]) == (None, None, None)


def test_only_with_the_right_and_only_the_own_organisation():
    s, other = Shop(), Shop()
    assert s.keeper.get("/stock/replenishment").status_code == 403
    assert {r["variant_id"] for r in rows(s)} == {s.variant["id"]}
    assert {r["variant_id"] for r in rows(other)} == {other.variant["id"]}
    assert s.owner.get("/stock/replenishment", params={"days": 5}).status_code == 422
