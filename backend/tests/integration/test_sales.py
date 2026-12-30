"""Phase 6: prices, quotations, orders, deliveries, returns, invoices, credit notes and payments.

The tax rate of 10% is made up. All amounts in the comments are worked out by hand.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal as D
from io import BytesIO
from uuid import uuid4

import pytest
from pypdf import PdfReader
from sqlalchemy import text

from app.core.db import uow
from tests.integration.helpers import owner_engine
from tests.integration.test_inventory import Depot
from tests.integration.test_purchasing import TODAY, WHY, key

TOMORROW = (TODAY + timedelta(days=1)).isoformat()
YESTERDAY = (TODAY - timedelta(days=1)).isoformat()


class Shop(Depot):
    """`rep` sells, `keeper` picks, `books` invoices and takes payments, `owner` approves."""

    def __init__(self, method="fifo", tax=False, stock=((100, 40),)):
        super().__init__(method)
        self.rep = self.world.api(self.world.member("sales_representative"))
        for quantity, price in stock:
            self.buy(quantity, price)
        self.settings(charges_tax=False)
        if tax:
            self.rate("STD", "10")
            self.settings(charges_tax=True, default_tax_code="STD")
        self.list = self.ok(
            self.books.post("/price-lists", {"name": "Trade", "includes_tax": False, "is_default": True}), 201
        )
        self.price("100")
        self.customer = self.new_customer("Baraka Stores")

    def settings(self, status=200, api=None, **extra):
        now = self.ok(self.books.get("/sales-settings"))
        body = {
            **now, "legal_name": "Mfano Traders Ltd", "address": "Kirinyaga Road, Nairobi", "tax_pin": "P000000000X",
            "payment_details": "Paybill 000000", **extra,
        }  # fmt: skip
        return self.ok((api or self.books).put("/sales-settings", body), status)

    def rate(self, code, percent, days_ago=0, status=201):
        body = {
            "code": code, "name": "Made up", "percent": percent, "source": "Invented for this test",
            "effective_from": (TODAY - timedelta(days=days_ago)).isoformat(),
        }  # fmt: skip
        return self.ok(self.books.post("/sales-tax-rates", body), status)

    def price(
        self, price, status=204, unit="piece", size=None, day=TODAY, api=None, variant=None, list_=None
    ):
        body = {
            "variant_id": (variant or self.variant)["id"], "unit_code": unit, "units_per_pack": size, "price": price,
            "effective_from": day if isinstance(day, str) else day.isoformat(),
        }  # fmt: skip
        r = (api or self.books).post(f"/price-lists/{(list_ or self.list)['id']}/prices", body)
        assert r.status_code == status, r.text
        return r.json() if r.content else None

    def new_customer(self, name, api=None, town="Nakuru"):
        body = {"name": name, "business_type": "retailer", "town": town, "area": "Section 58"}
        return self.ok((api or self.rep).post("/customers", body), 201)

    def terms(self, days=30, limit="100000", customer=None, status=200, api=None, **extra):
        c = (customer or self.customer)["id"]
        now = self.ok(self.books.get(f"/customers/{c}/account"))["terms"]
        body = {**now, "payment_days": days, "credit_limit": limit, **extra}
        return self.ok((api or self.books).put(f"/customers/{c}/terms", body), status)

    def account(self, customer=None):
        a = self.ok(self.books.get(f"/customers/{(customer or self.customer)['id']}/account"))
        return {k: D(v) for k, v in a.items() if isinstance(v, str) and v[-1].isdigit() and "." in v}

    def item(self, quantity="10", **extra):
        return {"variant_id": self.variant["id"], "unit_code": "piece", "quantity": str(quantity), **extra}

    def new_order(
        self, quantity="10", status=201, api=None, customer=None, items=None, warehouse=None, **line
    ):
        body = {
            "customer_id": (customer or self.customer)["id"], "warehouse_id": (warehouse or self.w)["id"],
            "deliver_to": "Kenyatta Avenue 5", "items": items or [self.item(quantity, **line)],
        }  # fmt: skip
        return self.ok((api or self.rep).post("/sales-orders", body, headers=key()), status)

    def so(self, order, api=None):
        return self.ok((api or self.owner).get(f"/sales-orders/{order['id']}"))

    def do(self, order, action, api=None, status=200, **body):
        if action in ("submit", "approve"):
            body.setdefault("version", self.so(order)["version"])
        return self.ok((api or self.rep).post(f"/sales-orders/{order['id']}/{action}", body), status)

    def confirmed(self, quantity="10", **kw):
        order = self.do(self.new_order(quantity, **kw), "submit")
        assert order["status"] == "confirmed", order["reasons"]
        return order

    def pick(self, order, *quantities, status=201, api=None):
        body = {"order_id": order["id"]}
        if quantities:
            body["items"] = [
                {"order_item_id": i["id"], "quantity": str(q)}
                for i, q in zip(order["items"], quantities, strict=False)
            ]
        return self.ok((api or self.keeper).post("/deliveries", body, headers=key()), status)

    def dn(self, delivery, action, api=None, status=200, **body):
        return self.ok((api or self.keeper).post(f"/deliveries/{delivery['id']}/{action}", body), status)

    def sent(self, order, *quantities):
        d = self.pick(order, *quantities)
        self.dn(d, "pack")
        return self.dn(d, "dispatch", carrier="Own van")

    def bill(self, order, status=201, api=None, total=None, headers=None):
        if total is None:
            total = self.ok(self.books.get(f"/sales-orders/{order['id']}/invoice-preview"))["total"]
        body = {"order_id": order["id"], "total": total}
        return self.ok((api or self.books).post("/invoices", body, headers=headers or key()), status)

    def inv(self, invoice):
        return self.ok(self.books.get(f"/invoices/{invoice['id']}"))

    def sold(self, quantity="10", **kw):
        order = self.confirmed(quantity, **kw)
        delivery = self.sent(order)
        return order, delivery, self.bill(order)

    def back(self, delivery, quantity, status=201, line=0, headers=None):
        body = {
            **WHY,
            "items": [{"delivery_item_id": delivery["items"][line]["id"], "quantity": str(quantity)}],
        }
        return self.ok(
            self.keeper.post(f"/deliveries/{delivery['id']}/returns", body, headers=headers or key()), status
        )

    def credit(self, invoice, status=201, api=None, line=0, **part):
        item = {"invoice_item_id": invoice["items"][line]["id"], **{k: str(v) for k, v in part.items()}}
        body = {"invoice_id": invoice["id"], **WHY, "items": [item]}
        return self.ok((api or self.books).post("/credit-notes", body, headers=key()), status)

    def decide(self, note, action="approve", api=None, status=200, note_="", **_):
        return self.ok(
            (api or self.owner).post(f"/credit-notes/{note['id']}/{action}", {"note": note_}), status
        )

    def paid(self, amount, status=201, api=None, customer=None, headers=None, **extra):
        body = {
            "customer_id": (customer or self.customer)["id"], "amount": str(amount), "method": "cash",
            "received_on": TODAY.isoformat(), **extra,
        }  # fmt: skip
        return self.ok((api or self.books).post("/customer-payments", body, headers=headers or key()), status)

    def quote(self, quantity="10", api=None, status=201, items=None, **line):
        body = {"customer_id": self.customer["id"], "items": items or [self.item(quantity, **line)]}
        return self.ok((api or self.rep).post("/quotations", body, headers=key()), status)

    def qdo(self, quote, action, api=None, status=200, **body):
        if action == "send":
            body = {"version": self.ok(self.owner.get(f"/quotations/{quote['id']}"))["version"]}
        return self.ok((api or self.rep).post(f"/quotations/{quote['id']}/{action}", body), status)

    def words(self, url, api=None, status=200):
        r = (api or self.books).get(url)
        assert r.status_code == status, r.text
        if status != 200:
            return r.json()
        assert r.headers["content-type"] == "application/pdf" and r.headers["cache-control"] == "no-store"
        assert r.headers["content-disposition"].startswith("attachment;")
        return " ".join(" ".join(p.extract_text() for p in PdfReader(BytesIO(r.content)).pages).split())


@pytest.fixture
def s():
    return Shop()


def sql(shop, statement, **values):
    """UPDATE as the owner of the tables, in this organisation only. `statement` ends with its WHERE."""
    table = statement.replace("DELETE FROM", "DELETE").split()[1]
    with owner_engine().begin() as c:
        c.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
        c.execute(text(f"{statement} AND tenant_id = :t"), {**values, "t": str(shop.world.tenant_id)})
        c.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))


# --- The whole way ---


def test_from_quotation_to_paid_invoice():
    s = Shop(tax=True)
    s.terms()
    q = s.quote(discount_percent="0")
    assert (q["number"], D(q["net"]), D(q["tax"]), D(q["total"])) == (
        f"QUO-{TODAY.year}-0001", 1000, 100, 1100,
    )  # fmt: skip
    assert s.qdo(q, "order", status=409, warehouse_id=s.w["id"])["code"] == "invalid_transition"
    s.qdo(q, "send")
    order = s.qdo(q, "order", status=201, warehouse_id=s.w["id"])
    assert (order["status"], order["quotation_number"]) == ("draft", q["number"])
    assert s.qdo(q, "order", status=409, warehouse_id=s.w["id"])["code"] == "invalid_transition"
    assert s.customer["status"] == "prospect"
    order = s.do(order, "submit")
    assert (order["status"], D(order["items"][0]["reserved"])) == ("confirmed", 10)
    assert s.ok(s.rep.get(f"/customers/{s.customer['id']}"))["status"] == "active"
    assert s.books.get(f"/sales-orders/{order['id']}/invoice-preview").json()["code"] == "nothing_to_invoice"
    d = s.sent(order)
    assert s.figures() == (D(90), D(3600))  # 10 of 100 left at 40
    d = s.dn(d, "deliver", delivered_on=TODAY.isoformat(), received_by_name="A. Mfano")
    assert (d["status"], d["received_by_name"]) == ("delivered", "A. Mfano")
    i = s.bill(order)
    assert (i["number"], D(i["net"]), D(i["tax"]), D(i["total"]), D(i["cost"])) == (
        f"INV-{TODAY.year}-0001", 1000, 100, 1100, 400,
    )  # fmt: skip
    assert i["due_on"] == (TODAY + timedelta(days=30)).isoformat()
    assert s.so(order)["status"] == "completed"
    p = s.paid(600, method="mpesa", reference="sfake00001")
    assert (p["number"], p["reference"], p["invoices"], D(p["unallocated"])) == (
        f"RCT-{TODAY.year}-0001", "SFAKE00001", [i["number"]], 0,
    )  # fmt: skip
    assert D(s.inv(i)["open"]) == 500
    p = s.paid(700)
    assert (D(s.inv(i)["open"]), D(p["unallocated"])) == (0, 200)
    assert s.account()["balance"] == -200
    s.balanced()


# --- Prices ---


def test_prices_have_dates_and_customers_have_lists(s):
    s.price("120", day=TOMORROW)
    row = s.ok(s.rep.get(f"/price-lists/{s.list['id']}/prices"))[0]
    assert (D(row["price"]), D(row["next_price"]), row["next_from"]) == (100, 120, TOMORROW)
    assert row["unit_cost"] is None and row["margin_percent"] is None  # Not for salespeople
    row = s.ok(s.books.get(f"/price-lists/{s.list['id']}/prices", params={"q": row["sku"]}))[0]
    assert (D(row["unit_cost"]), D(row["margin_percent"])) == (40, 60)
    assert s.ok(s.books.get(f"/price-lists/{s.list['id']}/prices", params={"q": "nothing"})) == []
    s.price("90")  # The later entry of the same day counts
    assert D(s.quote()["items"][0]["unit_price"]) == 90
    second = s.ok(s.books.post("/price-lists", {"name": "Dealers", "includes_tax": True}), 201)
    s.price("80", list_=second)
    s.terms(price_list_id=second["id"])
    q = s.quote()
    assert (q["includes_tax"], D(q["total"])) == (True, 800)
    s.price(None, list_=second)  # Off the list
    assert s.quote(status=422)["code"] == "price_missing"
    assert D(s.quote(unit_price="75")["total"]) == 750
    url = f"/price-lists/{second['id']}"
    assert s.ok(s.books.patch(url, {"is_active": False}))["is_active"] is False
    assert D(s.quote()["total"]) == 900  # Back to the standard list
    assert s.terms(price_list_id=second["id"], status=409)["code"] == "price_list_inactive"
    assert (
        s.books.patch(f"/price-lists/{s.list['id']}", {"is_active": False}).json()["code"]
        == "default_price_list"
    )
    assert (
        s.books.post("/price-lists", {"name": "trade", "includes_tax": True}).json()["code"] == "name_taken"
    )
    assert s.books.patch(url, {"name": "TRADE"}).json()["code"] == "name_taken"
    s.ok(s.books.patch(url, {"is_active": True, "is_default": True, "name": "Shops"}))
    assert [x["is_default"] for x in s.ok(s.rep.get("/price-lists"))] == [True, False]


def test_packs(s):
    s.terms()
    assert s.price("1100", unit="box", status=422)["code"] == "pack_size_required"
    s.price("1100", unit="box", size="12")
    order = s.confirmed(items=[{**s.item(2), "unit_code": "box"}])
    assert (D(order["total"]), D(order["items"][0]["ordered"])) == (2200, 24)
    s.sent(order, 18)  # One and a half boxs
    i = s.bill(order, total="1650")  # 1100 x 1.5
    assert D(i["items"][0]["quantity"]) == D("1.5")
    other = s.new_order(items=[{**s.item(1), "unit_code": "box", "units_per_pack": "10", "unit_price": "1"}])
    assert other["items"][0]["list_price"] is None  # Another size is not the same article
    assert s.new_order(items=[{**s.item(1), "unit_code": "nonsense"}], status=422)["code"] == "unknown_unit"
    assert (
        s.new_order(items=[{**s.item(1), "variant_id": str(uuid4())}], status=404)["code"]
        == "variant_not_found"
    )


def test_a_product_that_is_no_longer_sold(s):
    sql(s, "UPDATE variants SET is_active = false WHERE true")
    assert s.new_order(status=409)["code"] == "product_inactive"
    assert s.quote(status=409)["code"] == "product_inactive"


# --- Taxes and settings ---


def test_no_tax_is_supplied_or_guessed(s):
    assert s.ok(s.books.get("/sales-tax-rates")) == []
    assert s.settings(default_tax_code="STD", status=422)["code"] == "unknown_tax_code"
    assert s.settings(charges_tax=True, tax_pin="", status=422)["code"] == "tax_pin_missing"
    s.settings(charges_tax=True)
    assert s.quote(status=409)["code"] == "tax_code_missing"
    body = {"variant_id": s.variant["id"], "tax_code": "LOW"}
    assert s.books.put("/product-taxes", body).json()["code"] == "unknown_tax_code"
    missing = {"id": str(uuid4())}
    assert s.price("1", variant=missing, status=404)["code"] == "variant_not_found"
    r = s.books.put("/product-taxes", {"variant_id": missing["id"], "tax_code": None})
    assert r.json()["code"] == "variant_not_found"
    low = s.rate("LOW", "5")
    assert s.books.put("/product-taxes", body).status_code == 204
    assert D(s.quote()["tax"]) == 50
    url = f"/sales-tax-rates/{low['id']}/withdraw"
    assert s.books.post(url, WHY).status_code == 204
    assert s.books.post(url, WHY).json()["code"] == "invalid_transition"
    assert s.books.post(f"/sales-tax-rates/{uuid4()}/withdraw", WHY).status_code == 404
    assert s.quote(status=409)["code"] == "tax_rate_missing"
    assert s.books.put("/product-taxes", {**body, "tax_code": None}).status_code == 204
    assert s.quote(status=409)["code"] == "tax_code_missing"


def test_an_invoice_uses_the_tax_of_its_day_and_never_changes():
    s = Shop(tax=True)
    s.terms()
    order = s.confirmed()
    s.sent(order)
    seen = s.ok(s.books.get(f"/sales-orders/{order['id']}/invoice-preview"))["total"]
    s.rate("STD", "20")
    assert s.bill(order, total=seen, status=409)["code"] == "total_changed"
    i = s.bill(order)
    assert (D(i["tax"]), D(i["total"])) == (200, 1200)
    before = s.words(f"/invoices/{i['id']}/pdf")
    s.rate("STD", "30")
    s.settings(legal_name="Another Name Ltd", payment_details="Another account")
    assert s.words(f"/invoices/{i['id']}/pdf") == before
    assert "Mfano Traders Ltd" in before and "1,200.00" in before
    assert D(s.inv(i)["total"]) == 1200


def test_settings_have_one_editor_at_a_time_and_separate_series(s):
    now = s.ok(s.books.get("/sales-settings"))
    s.settings(footer="Goods remain ours until paid")
    assert s.books.put("/sales-settings", now).json()["code"] == "stale_version"
    assert s.settings(credit_prefix="INV", status=422)
    s.terms()
    s.sold()
    assert s.settings(invoice_prefix="CRN", credit_prefix="INV", status=409)["code"] == "prefix_used"
    s.settings(invoice_prefix="MT")
    assert s.sold()[2]["number"] == f"MT-{TODAY.year}-0002"  # The count goes on


# --- Quotations ---


def test_quotation_rules(s):
    q = s.quote()
    url = f"/quotations/{q['id']}"
    body = {"version": q["version"], "valid_until": TOMORROW, "note": "Free delivery", "items": [s.item(20)]}
    assert s.rep.put(url, {**body, "valid_until": YESTERDAY}).json()["code"] == "past_date"
    q = s.ok(s.rep.put(url, body))
    assert (D(q["total"]), q["note"]) == (2000, "Free delivery")
    assert s.rep.put(url, body).json()["code"] == "stale_version"
    assert s.rep.post(url + "/send", {"version": 1}).json()["code"] == "stale_version"
    assert s.qdo(q, "decline", status=409, **WHY)["code"] == "invalid_transition"
    s.qdo(q, "send")
    assert s.rep.put(url, {**body, "version": 3}).json()["code"] == "invalid_transition"
    assert s.rep.post(url + "/send", {"version": 3}).json()["code"] == "invalid_transition"
    assert s.qdo(q, "decline", **WHY)["close_reason"] == WHY["reason"]
    assert s.qdo(q, "cancel", status=409, **WHY)["code"] == "invalid_transition"
    old = {"customer_id": s.customer["id"], "valid_until": YESTERDAY, "items": [s.item()]}
    assert s.rep.post("/quotations", old).json()["code"] == "past_date"
    late, sent = s.quote(), s.quote()
    s.qdo(sent, "send")
    sql(
        s,
        "UPDATE quotations SET valid_until = :d WHERE id IN (:a, :b)",
        d=YESTERDAY,
        a=late["id"],
        b=sent["id"],
    )
    assert s.ok(s.rep.get(f"/quotations/{sent['id']}"))["is_expired"]
    assert s.qdo(late, "send", status=409)["code"] == "quotation_expired"
    assert s.qdo(sent, "order", status=409, warehouse_id=s.w["id"])["code"] == "quotation_expired"
    assert s.qdo(s.quote(), "cancel", **WHY)["status"] == "cancelled"


def test_a_special_price_is_not_promised_without_approval(s):
    q = s.quote(discount_percent="5")
    r = s.qdo(q, "send", status=409)
    assert (r["code"], r["reasons"]) == ("price_needs_approval", ["discount"])
    assert s.qdo(q, "send", s.owner)["status"] == "sent"
    s.settings(max_discount_percent="5")
    assert s.qdo(s.quote(discount_percent="5"), "send")["status"] == "sent"
    # A lower price is the same as a discount, and both together count together.
    q = s.quote(unit_price="96", discount_percent="2")  # 94.08
    assert s.qdo(q, "send", status=409)["reasons"] == ["discount"]


# --- Orders, limits and approval ---


def test_order_within_the_limits_needs_nobody(s):
    s.terms(limit="1000")
    order = s.confirmed()
    assert order["credit_released"] and order["reasons"] == []
    assert D(order["expected_margin"] or 0) == 0  # Hidden from the salesperson
    assert D(s.so(order)["expected_margin"]) == 600  # 1000 less 10 x 40
    assert s.do(order, "submit", status=409)["code"] == "invalid_transition"


def test_what_needs_approval_and_by_whom(s):
    s.terms(limit="1500")
    s.confirmed()
    order = s.do(s.new_order(discount_percent="1"), "submit")  # 1000 + 990 is more than 1500
    assert (order["status"], order["reasons"]) == ("submitted", ["discount", "credit_limit"])
    assert D(order["items"][0]["reserved"]) == 0
    assert (
        s.rep.post(f"/sales-orders/{order['id']}/approve", {"version": order["version"]}).status_code == 403
    )
    assert s.do(order, "approve", s.owner, 409, version=1)["code"] == "stale_version"
    assert s.do(order, "return", s.owner, **WHY)["status"] == "draft"
    assert s.do(order, "return", s.owner, 409, **WHY)["code"] == "invalid_transition"
    assert s.do(order, "approve", s.owner, 409)["code"] == "invalid_transition"
    s.do(order, "submit")
    assert s.so(order)["can_approve"] and not s.so(order, s.rep)["can_approve"]
    order = s.do(order, "approve", s.owner)
    assert (order["status"], order["credit_released"], D(order["items"][0]["reserved"])) == (
        "confirmed",
        True,
        10,
    )
    mine = s.do(s.new_order(20, api=s.owner), "submit", s.owner)
    assert s.do(mine, "approve", s.owner, 403)["code"] == "self_approval"
    second = s.world.api(s.world.member("tenant_administrator"))
    assert s.do(mine, "approve", second)["status"] == "confirmed"


def test_every_reason_is_found(s):
    s.terms(limit="100000")
    assert s.do(s.new_order(unit_price="99"), "submit")["reasons"] == ["discount"]
    s.price(None)
    assert s.do(s.new_order(unit_price="150"), "submit")["reasons"] == ["price"]
    s.price("100")
    s.terms(limit="100000", on_hold=True)
    assert s.do(s.new_order(), "submit")["reasons"] == ["on_hold"]
    s.terms(limit="100000", on_hold=False)
    i = s.sold()[2]
    sql(s, "UPDATE invoices SET due_on = :d WHERE id = :i", d=YESTERDAY, i=i["id"])
    assert s.do(s.new_order(), "submit")["reasons"] == ["overdue"]


def test_a_draft_is_checked_against_the_price_of_the_day(s):
    s.terms()
    order = s.new_order()
    s.price("130")
    order = s.do(order, "submit")
    assert (order["reasons"], D(order["items"][0]["list_price"]), D(order["total"])) == (
        ["discount"],
        130,
        1000,
    )
    q = s.quote()
    s.qdo(q, "send")
    s.price("200")
    ordered = s.qdo(q, "order", status=201, warehouse_id=s.w["id"])
    assert s.do(ordered, "submit")["status"] == "confirmed"  # The quotation still holds


def test_a_salesperson_takes_back_only_their_own_order(s):
    s.terms(limit="1")
    order = s.do(s.new_order(), "submit")
    address = s.world.member("sales_representative")
    other = s.world.api(address)
    assert s.do(order, "return", other, status=404, **WHY)["code"] == "sales_order_not_found"
    body = {"membership_id": str(s.world.membership_id(address)), "town": "Nakuru"}
    s.ok(s.owner.post("/assignments", body), 201)
    assert s.do(order, "return", other, status=403, **WHY)["code"] == "permission_denied"
    assert s.do(order, "return", **WHY)["status"] == "draft"


def test_changing_a_draft(s):
    order = s.new_order()
    url = f"/sales-orders/{order['id']}"
    body = {
        "version": order["version"],
        "warehouse_id": s.w["id"],
        "items": [s.item(3)],
        "deliver_to": "Gate B",
    }
    changed = s.ok(s.rep.put(url, body))
    assert (D(changed["total"]), changed["deliver_to"]) == (300, "Gate B")
    assert s.rep.put(url, body).json()["code"] == "stale_version"
    assert s.do(order, "submit", status=409, version=1)["code"] == "stale_version"
    s.terms()
    s.do(order, "submit")
    assert s.rep.put(url, {**body, "version": 3}).json()["code"] == "invalid_transition"
    assert s.new_order(warehouse={"id": str(uuid4())}, status=404)["code"] == "warehouse_not_found"
    s.ok(s.rep.patch(f"/customers/{s.customer['id']}", {"status": "archived", "version": 2}))
    assert s.new_order(status=409)["code"] == "customer_archived"


# --- Reserving and backorders ---


def test_backorder(s):
    s.terms()
    order = s.confirmed(130)
    line = order["items"][0]
    assert (D(line["reserved"]), D(line["missing"])) == (100, 30)
    assert s.reserve(1, status=409)["code"] == "not_enough_stock"
    s.sent(order)
    s.buy(50, 45)
    line = s.do(order, "reserve")["items"][0]
    assert (D(line["delivered"]), D(line["reserved"]), D(line["missing"])) == (100, 30, 0)
    s.balanced()
    s.sent(order)
    assert (s.so(order)["status"], D(s.so(order)["items"][0]["to_invoice"])) == ("confirmed", 130)
    s.bill(order)
    assert s.so(order)["status"] == "completed"
    assert s.do(order, "reserve", status=409)["code"] == "invalid_transition"
    s.balanced()


def test_two_salespeople_cannot_sell_the_same_goods(s):
    s.terms(limit="1000000")
    orders = [s.new_order(30) for _ in range(6)]
    with ThreadPoolExecutor(6) as pool:
        done = list(
            pool.map(lambda o: s.rep.post(f"/sales-orders/{o['id']}/submit", {"version": 1}).json(), orders)
        )
    assert sum(D(o["items"][0]["reserved"]) for o in done) == 100
    s.balanced()


def test_the_credit_limit_holds_against_orders_at_the_same_moment(s):
    s.terms(limit="2500")
    orders = [s.new_order() for _ in range(5)]
    with ThreadPoolExecutor(5) as pool:
        done = list(
            pool.map(lambda o: s.rep.post(f"/sales-orders/{o['id']}/submit", {"version": 1}).json(), orders)
        )
    assert sorted(o["status"] for o in done) == ["confirmed"] * 2 + ["submitted"] * 3


def test_cancel_and_close(s):
    s.terms()
    order = s.confirmed(60)
    assert s.do(order, "close", status=409, **WHY)["code"] == "nothing_delivered"
    d = s.pick(order, 20)
    assert s.do(order, "cancel", status=409, **WHY)["code"] == "delivery_open"
    s.dn(d, "cancel", **WHY)
    s.balanced()
    s.do(order, "cancel", **WHY)
    s.reserve(100)
    assert s.do(order, "cancel", status=409, **WHY)["code"] == "invalid_transition"
    sql(s, "UPDATE stock_balances SET reserved = 0 WHERE true")
    sql(s, "UPDATE reservations SET status = 'released', closed_at = now() WHERE true")
    order = s.confirmed(60)
    s.sent(order, 20)
    assert s.do(order, "cancel", status=409, **WHY)["code"] == "already_delivered"
    d = s.pick(order, 5)
    assert s.do(order, "close", status=409, **WHY)["code"] == "delivery_open"
    s.dn(d, "cancel", **WHY)
    closed = s.do(order, "close", **WHY)
    assert (closed["status"], closed["closed_short"], D(closed["items"][0]["reserved"])) == (
        "confirmed",
        True,
        0,
    )
    assert s.do(order, "close", status=409, **WHY)["code"] == "invalid_transition"
    assert s.pick(order, status=409)["code"] == "nothing_to_deliver"
    s.bill(order)
    assert s.so(order)["status"] == "completed"
    s.balanced()


# --- Payment before delivery ---


def test_who_has_no_credit_pays_first(s):
    order = s.confirmed()
    assert not order["credit_released"]
    d = s.pick(order)
    s.dn(d, "pack")
    r = s.dn(d, "dispatch", status=409)
    assert r["code"] == "payment_missing" and "1000" not in str(r)
    s.paid(999)
    assert s.dn(d, "dispatch", status=409)["code"] == "payment_missing"
    s.paid(1)
    s.dn(d, "dispatch")
    i = s.bill(order)
    assert (D(i["open"]), i["due_on"]) == (0, TODAY.isoformat())  # The deposits were used
    assert len(i["payments"]) == 2
    s.balanced()


def test_the_same_deposit_does_not_pay_for_two_orders(s):
    s.paid(1000)
    first, second = s.confirmed(), s.confirmed()
    s.sent(first)
    d = s.pick(second)
    s.dn(d, "pack")
    assert s.dn(d, "dispatch", status=409)["code"] == "payment_missing"
    s.bill(first)
    assert s.dn(d, "dispatch", status=409)["code"] == "payment_missing"
    assert s.do(second, "release", s.rep, 403, **WHY)["code"] == "permission_denied"
    assert s.so(second)["can_release"]
    s.do(second, "release", s.owner, **WHY)
    assert s.do(second, "release", s.owner, 409, **WHY)["code"] == "invalid_transition"
    s.dn(d, "dispatch")
    assert s.do(first, "release", s.owner, 409, **WHY)["code"] == "invalid_transition"


def test_a_stopped_customer_gets_nothing_until_somebody_releases_it(s):
    s.terms()
    order = s.confirmed()
    d = s.pick(order)
    s.dn(d, "pack")
    s.terms(on_hold=True)
    assert s.dn(d, "dispatch", status=409)["code"] == "customer_on_hold"
    s.do(order, "release", s.owner, **WHY)
    s.dn(d, "dispatch")
    mine = s.new_order(api=s.owner)
    s.do(mine, "submit", s.owner)
    s.do(mine, "approve", s.world.api(s.world.member("tenant_administrator")))
    assert s.do(mine, "release", s.owner, 403, **WHY)["code"] == "self_approval"


# --- Deliveries ---


def test_picking(s):
    s.terms()
    order = s.confirmed(30)
    todo = s.ok(s.keeper.get("/deliveries/to-pick"))
    assert [(p["order_number"], D(p["lines"][0]["reserved"])) for p in todo] == [(order["number"], 30)]
    assert "price" not in str(todo) and "total" not in str(todo)
    assert s.pick(order, 31, status=409)["code"] == "not_enough_stock"
    line = {"order_item_id": str(uuid4()), "quantity": "1"}
    r = s.keeper.post("/deliveries", {"order_id": order["id"], "items": [line]})
    assert r.json()["code"] == "order_line_not_found"
    assert s.keeper.post("/deliveries", {"order_id": str(uuid4())}).json()["code"] == "sales_order_not_found"
    assert s.pick(s.new_order(), status=409)["code"] == "invalid_transition"
    d = s.pick(order, 10)
    assert (d["status"], d["number"], D(d["items"][0]["quantity"])) == (
        "picking",
        f"DN-{TODAY.year}-0001",
        10,
    )
    assert s.dn(d, "dispatch", status=409)["code"] == "invalid_transition"
    assert s.dn(d, "deliver", status=409, delivered_on=TODAY.isoformat())["code"] == "invalid_transition"
    assert s.back(d, 1, status=409)["code"] == "invalid_transition"
    s.dn(d, "pack")
    assert s.dn(d, "pack", status=409)["code"] == "invalid_transition"
    s.dn(d, "dispatch", carrier="Own van")
    assert s.dn(d, "cancel", status=409, **WHY)["code"] == "invalid_transition"
    assert s.dn(d, "deliver", status=422, delivered_on=TOMORROW)["code"] == "future_date"
    assert s.dn(d, "deliver", status=422, delivered_on=YESTERDAY)["code"] == "before_dispatch"
    s.balanced()


def test_the_oldest_expiry_is_picked_and_expired_goods_stay():
    s = Shop(stock=())
    soon, later = (TODAY + timedelta(days=5)).isoformat(), (TODAY + timedelta(days=90)).isoformat()

    def lot(quantity, day):
        order = s.approved(items=[s.line(quantity=str(quantity), price="40")], incoterm="LOCAL")
        item = {
            "order_item_id": order["items"][0]["id"],
            "received": str(quantity),
            "rejected": "0",
            "expires_on": day,
        }
        body = {"order_id": order["id"], "received_on": TODAY.isoformat(), "items": [item]}
        s.ok(s.store.post("/receipts", body, headers=key()), 201)

    lot(10, later)
    lot(10, soon)
    s.terms()
    order = s.confirmed(15)
    d = s.pick(order, 12)
    first = min(d["items"], key=lambda i: D(i["quantity"]))
    assert sorted(D(i["quantity"]) for i in d["items"]) == [2, 10]
    s.dn(d, "pack")
    sql(s, "UPDATE stock_batches SET expires_on = :y WHERE expires_on = :d", y=YESTERDAY, d=soon)
    assert s.dn(d, "dispatch", status=409)["code"] == "batch_expired"
    s.dn(d, "cancel", **WHY)
    line = s.do(order, "reserve")["items"][0]
    assert (D(line["reserved"]), D(line["missing"])) == (10, 5)
    assert first["batch_number"] in {i["batch_number"] for i in s.pick(order)["items"]}
    s.balanced()


@pytest.mark.parametrize(("method", "first", "second"), [("fifo", 400, 1000), ("weighted_average", 700, 700)])
def test_cost_of_goods_sold(method, first, second):
    """10 at 40 and 10 at 100. FIFO sells the cheap ones first, the average is 70."""
    s = Shop(method, stock=((10, 40), (10, 100)))
    s.terms()
    order = s.confirmed(20)
    s.sent(order, 10)
    assert D(s.bill(order)["cost"]) == first
    s.sent(order, 10)
    assert D(s.bill(order)["cost"]) == second
    assert s.figures() == (0, 0)
    s.balanced()


# --- Returns ---


def test_goods_that_were_not_invoiced_come_back(s):
    s.terms()
    order = s.confirmed()
    d = s.sent(order)
    r = s.back(d, 4)
    assert r["returns"][0]["number"] == f"RET-{TODAY.year}-0001" and D(r["items"][0]["returned"]) == 4
    assert s.figures() == (D(94), D(3760))
    places = {p["bin_code"]: D(p["on_hand"]) for p in s.stock()["places"]}
    assert places["HOLD"] == 4  # Not for sale until somebody checked them
    line = s.so(order)["items"][0]
    assert (D(line["to_invoice"]), D(line["to_credit"]), D(line["missing"])) == (6, 0, 0)
    assert D(s.bill(order)["total"]) == 600
    assert s.back(d, 7, status=409)["code"] == "too_many_returned"
    line = {"delivery_item_id": str(uuid4()), "quantity": "1"}
    r = s.keeper.post(f"/deliveries/{d['id']}/returns", {**WHY, "items": [line]}, headers=key())
    assert r.json()["code"] == "delivery_line_not_found"
    s.balanced()


def test_invoiced_goods_that_come_back_need_a_credit_note(s):
    s.terms()
    order, d, i = s.sold()
    s.back(d, 3)
    line = s.so(order)["items"][0]
    assert (D(line["to_credit"]), D(line["to_invoice"])) == (3, 0)
    n = s.credit(i, quantity=3)
    assert D(s.so(order)["items"][0]["to_credit"]) == 0  # Asked for, not asked for twice
    assert (n["status"], n["number"], D(n["total"])) == ("submitted", None, 300)
    assert D(s.inv(i)["open"]) == 1000  # No effect yet
    assert s.decide(n, api=s.books, status=403)["code"] == "self_approval"
    n = s.decide(n)
    assert n["number"] == f"CRN-{TODAY.year}-0001"
    assert (D(s.inv(i)["open"]), D(s.inv(i)["credited"])) == (700, 300)
    assert s.decide(n, status=409)["code"] == "invalid_transition"
    s.balanced()


def test_no_cost_is_lost_when_returns_mix_deliveries():
    """10 at 40 invoiced, then 10 at 100 sent. The first ten come back: 1,000 stay spent and nothing is to invoice."""
    s = Shop(stock=((10, 40), (10, 100)))
    s.terms()
    order = s.confirmed(20)
    first = s.sent(order, 10)
    s.bill(order)
    s.sent(order, 10)
    s.back(first, 10)
    assert s.so(order)["status"] == "completed"
    with uow("app", tenant_id=s.world.tenant_id) as db:
        invoiced = db.execute(text("SELECT sum(cost) FROM invoice_items")).scalar()
        cost, free = db.execute(text("SELECT sum(cost), sum(uninvoiced_cost) FROM sales_return_items")).one()
        spent = db.execute(text("SELECT sum(expense) FROM stock_movements")).scalar()
    assert (invoiced, cost, free, spent) == (400, 400, 1000, 1000)
    assert invoiced - (cost - free) == spent
    s.balanced()


# --- Invoices and credit notes ---


def test_an_invoice_is_posted_once(s):
    s.terms()
    order = s.confirmed()
    s.sent(order)
    k = key()
    i = s.bill(order, headers=k)
    assert s.bill(order, total=i["total"], headers=k)["id"] == i["id"]
    assert s.bill(order, total=i["total"], status=409)["code"] == "invalid_transition"
    assert (
        s.books.post("/invoices", {"order_id": order["id"], "total": "1"}).status_code == 422
    )  # Needs a key


def test_invoice_numbers_have_no_gaps(s):
    s.terms(limit="1000000")
    orders = [s.confirmed(5) for _ in range(8)]
    for o in orders:
        s.sent(o)

    def post(o):
        return s.books.post("/invoices", {"order_id": o["id"], "total": "500"}, headers=key())

    with ThreadPoolExecutor(8) as pool:
        twice = list(pool.map(post, orders + orders))
    numbers = sorted(r.json()["number"] for r in twice if r.status_code == 201)
    assert numbers == [f"INV-{TODAY.year}-{n:04d}" for n in range(1, 9)]
    assert {r.status_code for r in twice} == {201, 409}


def test_the_database_itself_refuses_to_change_an_invoice(s):
    s.terms()
    i = s.sold()[2]
    for statement in (
        "UPDATE invoices SET total = 1", "UPDATE invoices SET buyer = '{}'", "DELETE FROM invoices",
        "UPDATE invoice_items SET net = 1", "DELETE FROM invoice_items", "UPDATE customer_payments SET amount = 1",
        "DELETE FROM payment_allocations", "UPDATE credit_notes SET total = 1", "DELETE FROM sales_orders",
    ):  # fmt: skip
        with (
            pytest.raises(Exception, match="permission denied"),
            uow("app", tenant_id=s.world.tenant_id) as db,
        ):
            db.execute(text(statement))
    assert D(s.inv(i)["total"]) == 1000


def test_credit_limits_of_an_invoice(s):
    s.terms()
    i = s.sold(3)[2]
    assert s.credit(i, quantity=4, status=409)["code"] == "too_much_credited"
    assert s.credit(i, amount="300.01", status=409)["code"] == "too_much_credited"
    both = {"invoice_item_id": i["items"][0]["id"], "quantity": "1", "amount": "1"}
    body = {"invoice_id": i["id"], **WHY, "items": [both]}
    assert s.books.post("/credit-notes", body, headers=key()).status_code == 422
    r = s.books.post(
        "/credit-notes",
        {**body, "items": [{**both, "invoice_item_id": str(uuid4()), "amount": None}]},
        headers=key(),
    )
    assert r.json()["code"] == "invoice_line_not_found"
    n = s.credit(i, amount="30")  # A lower price: 270 for 3
    assert s.decide(n, "reject", status=422)["code"] == "reason_required"
    assert s.decide(n, "reject", note_="No")["decision_note"] == "No"
    assert s.words(f"/credit-notes/{n['id']}/pdf", status=409)["code"] == "invalid_transition"
    s.decide(s.credit(i, amount="30"))
    s.decide(s.credit(i, quantity=1))  # A third of what is left: 90
    assert D(s.inv(i)["open"]) == 180
    last = s.credit(i, quantity=2)
    assert D(last["total"]) == 180
    s.decide(last)
    assert D(s.inv(i)["open"]) == 0
    assert s.credit(i, quantity=1, status=409)["code"] == "too_much_credited"
    r = s.credit(i, amount="1", status=409)
    assert r["code"] == "too_much_credited"
    free = s.sold(1, unit_price="100")[2]
    s.decide(s.credit(free, amount="100"))
    assert s.credit(free, quantity=1, status=409)["code"] == "nothing_to_credit"


def test_credit_on_a_paid_invoice_gives_the_money_back_to_the_account(s):
    s.terms()
    i = s.sold()[2]
    s.paid(600)
    s.paid(400)
    s.decide(s.credit(i, quantity=5))
    x = s.inv(i)
    assert (D(x["open"]), D(x["paid"]), D(x["credited"])) == (0, 500, 500)
    assert [D(p["amount"]) for p in x["payments"]] == [500]  # The later payment went first
    assert (s.account()["unallocated"], s.account()["balance"]) == (500, -500)
    second = s.sold(2)[2]
    assert D(s.inv(second)["open"]) == 0  # Used for the next invoice
    assert s.account()["unallocated"] == 300


def test_reference_of_the_tax_authority(s):
    s.terms()
    a, b = s.sold()[2], s.sold()[2]
    assert "was not sent to KRA eTIMS" in s.words(f"/invoices/{a['id']}/pdf")
    url = f"/invoices/{a['id']}/fiscal-reference"
    assert s.ok(s.books.put(url, {"reference": "MADE-UP-1"}))["fiscal_reference"] == "MADE-UP-1"
    r = s.books.put(f"/invoices/{b['id']}/fiscal-reference", {"reference": "MADE-UP-1"})
    assert r.json()["code"] == "reference_used"
    page = s.words(f"/invoices/{a['id']}/pdf")
    assert "KRA eTIMS reference: MADE-UP-1" in page and "was not sent" not in page
    n = s.credit(a, quantity=1)
    url = f"/credit-notes/{n['id']}/fiscal-reference"
    assert s.books.put(url, {"reference": "MADE-UP-2"}).json()["code"] == "invalid_transition"
    s.decide(n)
    assert s.ok(s.books.put(url, {"reference": "MADE-UP-2"}))["fiscal_reference"] == "MADE-UP-2"


# --- Payments ---


def test_the_same_payment_is_recorded_once(s):
    k = key()
    p = s.paid(100, method="mpesa", reference="QFAKE1", headers=k)
    assert s.paid(100, method="mpesa", reference="QFAKE1", headers=k)["id"] == p["id"]
    assert s.paid(100, method="mpesa", reference="qfake1", status=409)["code"] == "duplicate_payment"
    other = s.new_customer("Other Shop")
    assert (
        s.paid(100, customer=other, method="mpesa", reference="QFAKE1", status=409)["code"]
        == "duplicate_payment"
    )
    assert s.paid(100, method="bank", status=422)
    assert s.paid(100, received_on=TOMORROW, status=422)["code"] == "future_date"
    customers = [s.new_customer(f"Shop number {n}{n}{n}", town=f"Town {n}") for n in range(5)]

    def post(c):
        body = {
            "customer_id": c["id"],
            "amount": "5",
            "method": "bank",
            "reference": "FT-9",
            "received_on": TODAY.isoformat(),
        }
        return s.books.post("/customer-payments", body, headers=key()).status_code

    with ThreadPoolExecutor(5) as pool:
        assert sorted(pool.map(post, customers)) == [201, 409, 409, 409, 409]


def test_allocation(s):
    s.terms()
    a, b = s.sold()[2], s.sold()[2]
    part = [{"invoice_id": b["id"], "amount": "250"}]
    p = s.paid(400, allocations=part)
    assert (p["invoices"], D(p["unallocated"]), D(s.inv(a)["open"])) == ([b["number"]], 150, 1000)
    url = f"/customer-payments/{p['id']}/allocate"
    assert (
        s.books.post(url, {"allocations": [{"invoice_id": a["id"], "amount": "151"}]}).json()["code"]
        == "over_allocated"
    )
    p = s.ok(s.books.post(url, {}))
    assert (D(p["unallocated"]), D(s.inv(a)["open"])) == (0, 850)
    assert s.books.post(url, {}).json()["code"] == "nothing_to_allocate"
    assert (
        s.paid(2000, status=409, allocations=[{"invoice_id": a["id"], "amount": "851"}])["code"]
        == "over_allocated"
    )
    foreign = s.new_customer("Other Shop")
    assert s.paid(5, customer=foreign, status=422, allocations=part)["code"] == "invoice_not_open"
    r = s.ok(s.books.post(f"/customer-payments/{p['id']}/reverse", WHY))
    assert (r["reversal_reason"], r["invoices"], D(r["unallocated"])) == (WHY["reason"], [], 0)
    assert (D(s.inv(a)["open"]), D(s.inv(b)["open"])) == (1000, 1000)
    assert s.books.post(f"/customer-payments/{p['id']}/reverse", WHY).json()["code"] == "invalid_transition"
    assert s.books.post(url, {}).json()["code"] == "invalid_transition"
    assert "REVERSED" in s.words(f"/customer-payments/{p['id']}/pdf")
    s.paid(400, method="bank", reference="X-1")


def test_payments_and_credits_at_the_same_moment_add_up(s):
    s.terms()
    i = s.sold()[2]
    n = s.credit(i, quantity=5)
    with ThreadPoolExecutor(5) as pool:
        jobs = [pool.submit(s.paid, 300) for _ in range(4)] + [pool.submit(s.decide, n)]
        for j in jobs:
            j.result()
    x = s.inv(i)
    assert (D(x["paid"]), D(x["credited"]), D(x["open"])) == (500, 500, 0)
    assert s.account()["unallocated"] == 700


def test_statement_and_ageing(s):
    s.terms()
    i = s.sold()[2]
    p = s.paid(300)
    s.decide(s.credit(i, quantity=1))
    s.ok(s.books.post(f"/customer-payments/{p['id']}/reverse", WHY))
    sql(
        s,
        "UPDATE invoices SET issued_on = :a, due_on = :b WHERE true",
        a=TODAY - timedelta(days=100),
        b=TODAY - timedelta(days=45),
    )
    url = f"/customers/{s.customer['id']}/statement"
    x = s.ok(s.books.get(url))
    assert (D(x["opening"]), D(x["closing"])) == (1000, 900)
    assert sorted((x_["kind"], D(x_["amount"])) for x_ in x["lines"]) == [
        ("credit_note", -100), ("payment", -300), ("reversal", 300),
    ]  # fmt: skip
    assert "900.00" in s.words(url + "/pdf")
    long = {"from_day": "2020-01-01", "to_day": TODAY.isoformat()}
    assert s.books.get(url, params=long).json()["code"] == "invalid_period"
    assert (
        s.books.get(url, params={"from_day": TOMORROW, "to_day": YESTERDAY}).json()["code"]
        == "invalid_period"
    )
    rows = s.ok(s.books.get("/receivables"))
    assert [(r["customer_name"], D(r["days_31_60"]), D(r["total"]), D(r["not_due"])) for r in rows] == [
        ("Baraka Stores", 900, 900, 0)
    ]
    assert [x["number"] for x in s.ok(s.rep.get("/invoices", params={"overdue": True}))["items"]] == [
        i["number"]
    ]


def test_a_statement_has_a_limit(s, monkeypatch):
    from app.domains.sales import billing

    monkeypatch.setattr(billing, "MAX_LINES", 1)
    s.paid(1)
    url = f"/customers/{s.customer['id']}/statement"
    assert s.books.get(url).status_code == 200
    s.paid(2)
    assert s.books.get(url).json()["code"] == "period_too_long"


# --- Papers ---


def test_papers_say_what_they_are():
    s = Shop(tax=True)
    s.terms(billing_name="Baraka Stores Ltd", tax_pin="p000000001x")
    q = s.quote(discount_percent="0")
    assert "Draft, not binding" in s.words(f"/quotations/{q['id']}/pdf", s.rep)
    order = s.new_order()
    assert s.words(f"/sales-orders/{order['id']}/pro-forma", status=409)["code"] == "invalid_transition"
    s.do(order, "submit")
    page = s.words(f"/sales-orders/{order['id']}/pro-forma")
    assert "This is a pro forma, not an invoice" in page and "1,100.00" in page
    d = s.sent(order)
    page = s.words(f"/deliveries/{d['id']}/pdf", s.keeper)
    assert "Delivery note" in page and "Kenyatta Avenue 5" in page
    assert "100.00" not in page and "P000000000X" not in page  # No prices for the driver
    i = s.bill(order)
    page = s.words(f"/invoices/{i['id']}/pdf")
    for word in (
        "Baraka Stores Ltd",
        "P000000001X",
        "P000000000X",
        "STD 10%",
        "1,000.00",
        "100.00",
        "1,100.00",
        i["number"],
    ):
        assert word in page
    n = s.decide(s.credit(i, quantity=1))
    page = s.words(f"/credit-notes/{n['id']}/pdf")
    assert i["number"] in page and "110.00" in page and WHY["reason"] in page
    p = s.paid(2000)
    page = s.words(f"/customer-payments/{p['id']}/pdf")
    assert "1,010.00 kept on account" in page
    draft = s.draft()
    assert s.buyer.get(f"/purchase-orders/{draft['id']}/pdf").json()["code"] == "invalid_transition"
    po = s.approved()
    assert "Zawadi Imports" in s.words(f"/purchase-orders/{po['id']}/pdf", s.buyer)
    assert s.rep.get(f"/purchase-orders/{po['id']}/pdf").status_code == 403
    cancelled = s.pick(s.confirmed())
    s.dn(cancelled, "cancel", **WHY)
    assert s.words(f"/deliveries/{cancelled['id']}/pdf", s.keeper, 409)["code"] == "invalid_transition"


def test_text_in_papers_cannot_do_anything(s):
    evil = '<img src="file:///etc/passwd"/><b>&amp; <a href="http://169.254.169.254/">x</a>'
    s.settings(address=evil, payment_details=evil)
    s.terms(billing_name=evil, billing_address=evil)
    page = s.words(f"/quotations/{s.quote()['id']}/pdf")
    assert "file:///etc/passwd" in page and "root:" not in page  # Printed as text
    many = s.quote(items=[s.item(n + 1) for n in range(100)])
    assert "Page 1 of" in s.words(f"/quotations/{many['id']}/pdf")


def test_nothing_is_printed_or_invoiced_without_a_seller():
    s = Shop()
    sql(s, "DELETE FROM sales_settings WHERE true")
    s.terms()
    assert s.words(f"/quotations/{s.quote()['id']}/pdf", status=409)["code"] == "seller_missing"
    order = s.confirmed()
    s.sent(order)
    assert s.bill(order, status=409)["code"] == "seller_missing"


# --- Who may do and see what ---


def test_a_salesperson_sees_only_their_customers_and_no_costs(s):
    s.terms()
    order, d, i = s.sold()
    n = s.credit(i, quantity=1)
    p = s.paid(10)
    q = s.quote()
    stranger = s.world.api(s.world.member("sales_representative"))
    for path in (
        f"/sales-orders/{order['id']}", f"/invoices/{i['id']}", f"/quotations/{q['id']}", f"/deliveries/{d['id']}",
        f"/customer-payments/{p['id']}", f"/customers/{s.customer['id']}/account",
        f"/customers/{s.customer['id']}/statement", f"/invoices/{i['id']}/pdf", f"/quotations/{q['id']}/pdf",
        f"/sales-orders/{order['id']}/pro-forma", f"/deliveries/{d['id']}/pdf",
        f"/customer-payments/{p['id']}/pdf", f"/customers/{s.customer['id']}/statement/pdf",
        f"/credit-notes/{n['id']}/pdf",
    ):  # fmt: skip
        assert stranger.get(path).status_code == 404, path
        assert s.rep.get(path).status_code in (200, 409), path
    for path in (
        "/sales-orders",
        "/invoices",
        "/quotations",
        "/deliveries",
        "/customer-payments",
        "/credit-notes",
    ):
        assert s.ok(stranger.get(path))["items"] == [], path
        assert s.ok(s.rep.get(path))["items"], path
    assert s.ok(stranger.get("/receivables")) == []
    assert s.new_order(api=stranger, status=404)["code"] == "customer_not_found"
    assert s.quote(api=stranger, status=404)["code"] == "customer_not_found"
    assert s.do(order, "submit", stranger, 404)["code"] == "sales_order_not_found"
    assert s.rep.get(f"/invoices/{i['id']}").json()["cost"] is None
    assert s.rep.get(f"/sales-orders/{order['id']}").json()["expected_margin"] is None


def test_roles(s):
    s.terms()
    order, _, i = s.sold()
    marketer = s.world.api(s.world.member("field_marketer"))
    assert marketer.get("/sales-orders").status_code == 403
    assert s.keeper.get(f"/sales-orders/{order['id']}").status_code == 403
    assert s.keeper.get(f"/invoices/{i['id']}").status_code == 403
    assert s.paid(1, api=s.rep, status=403) and s.credit(i, api=s.rep, status=403, quantity=1)
    assert s.bill(order, api=s.rep, total="1", status=403) and s.terms(api=s.rep, status=403)
    assert s.price("1", api=s.rep, status=403) and s.settings(api=s.rep, status=403)
    assert s.pick(order, api=s.rep, status=403)
    auditor = s.world.api(s.world.member("auditor"))
    assert s.ok(auditor.get(f"/invoices/{i['id']}"))["cost"] is not None
    assert s.new_order(api=auditor, status=403)


def test_a_warehouse_of_one_branch(s):
    s.terms()
    other = s.warehouse("MSA")
    order = s.confirmed()
    d = s.pick(order)
    guard = s.world.api(s.world.member("warehouse_attendant", branch=other["branch_id"]))
    assert s.ok(guard.get("/deliveries"))["items"] == [] and s.ok(guard.get("/deliveries/to-pick")) == []
    assert guard.get(f"/deliveries/{d['id']}").status_code == 404
    assert s.dn(d, "pack", guard, 404)["code"] == "delivery_not_found"
    assert s.pick(order, api=guard, status=404)["code"] == "sales_order_not_found"


def test_proof_of_delivery(s):
    import base64

    from PIL import Image

    s.terms()
    d = s.sent(s.confirmed())
    out = BytesIO()
    Image.new("RGB", (40, 40), "white").save(out, "JPEG")
    body = {
        "id": str(uuid4()), "owner": "delivery", "owner_id": d["id"], "kind": "photo", "title": "Signed note",
        "content": base64.b64encode(out.getvalue()).decode(),
    }  # fmt: skip
    assert s.rep.post("/documents", body).status_code == 403
    s.ok(s.keeper.post("/documents", body), 201)
    listed = {"owner": "delivery", "owner_id": d["id"]}
    assert len(s.ok(s.rep.get("/documents", params=listed))) == 1
    url = f"/documents/{body['id']}"
    assert s.rep.get(url + "/content").status_code == 200
    stranger = s.world.api(s.world.member("sales_representative"))
    other = s.warehouse("MSA")
    guard = s.world.api(s.world.member("warehouse_attendant", branch=other["branch_id"]))
    for api in (stranger, guard):
        assert api.get(url + "/content").status_code == 404
        assert api.get("/documents", params=listed).status_code == 404
    assert guard.post(url + "/remove", WHY).status_code == 404
    assert s.rep.post(url + "/remove", WHY).status_code in (403, 404)
    assert s.buyer.get(url + "/content").status_code == 404


def test_names_and_photos_of_deliveries_expire(s):
    from app.domains.privacy.service import apply_retention

    s.terms()
    d = s.sent(s.confirmed())
    s.dn(d, "deliver", delivered_on=TODAY.isoformat(), received_by_name="A. Mfano")
    with uow("app", tenant_id=s.world.tenant_id) as db:
        assert apply_retention(db, s.world.tenant_id).delivery_people == 0
    sql(s, "UPDATE deliveries SET delivered_on = :d WHERE true", d=TODAY - timedelta(days=800))
    with uow("app", tenant_id=s.world.tenant_id) as db:
        assert apply_retention(db, s.world.tenant_id).delivery_people == 1
    assert s.dn(d, "pack", status=409)
    assert s.ok(s.keeper.get(f"/deliveries/{d['id']}"))["received_by_name"] is None


# --- Customers recorded twice ---


def test_merge(s):
    def contacts(c, *phones):
        body = {"contacts": [{"name": "Mfano", "phone": p, "notice_given": True} for p in phones]}
        return s.ok(s.rep.put(f"/customers/{c['id']}/contacts", body))

    twin = s.new_customer("Barraka Store", town="Naivasha")
    contacts(s.customer, "0712000001", "0712000002")
    contacts(twin, "0712000002", "0712000003", "0712000004")
    s.reserve(5, api=s.rep, customer_id=twin["id"])
    url = f"/customers/{twin['id']}/merge"
    assert s.rep.post(url, {"into_id": s.customer["id"]}).status_code == 403  # Not everybody's customers
    assert s.owner.post(url, {"into_id": twin["id"]}).json()["code"] == "same_customer"
    s.terms(customer=twin)
    order = s.new_order(customer=twin)
    assert s.owner.post(url, {"into_id": s.customer["id"]}).json()["code"] == "customer_has_documents"
    r = s.ok(
        s.owner.post(f"/customers/{s.customer['id']}/merge", {"into_id": twin["id"]})
    )  # The other way round
    assert r["id"] == twin["id"] and len(r["contacts"]) == 3
    gone = s.ok(s.owner.get(f"/customers/{s.customer['id']}"))
    assert (gone["status"], gone["contacts"]) == ("archived", [])
    assert s.owner.post(url, {"into_id": s.customer["id"]}).json()["code"] == "customer_archived"
    patch = {"status": "active", "version": gone["version"]}
    assert s.owner.patch(f"/customers/{gone['id']}", patch).json()["code"] == "customer_merged"
    assert s.so(order)["customer_id"] == twin["id"]


# --- Dashboard and assistant ---


def test_dashboard_counts_returns_and_credits(s):
    s.terms()
    assert s.ok(s.owner.get("/dashboard"))["sales"] is None
    _, d, i = s.sold()  # 1000 net, cost 400
    s.back(d, 2)  # 80 of the cost come back
    s.decide(s.credit(i, quantity=2))
    s.do(s.new_order(discount_percent="50"), "submit")
    s.paid(100)
    x = s.ok(s.owner.get("/dashboard"))["sales"]
    figures = ("net_sales", "gross_profit", "margin_percent", "receivable", "overdue")
    assert [D(x[k]) for k in figures] == [800, 480, 60, 700, 0]  # 800 less 320
    assert (x["orders_waiting"], x["orders_open"], x["own_only"]) == (1, 0, False)
    mine = s.ok(s.rep.get("/dashboard"))["sales"]
    assert (D(mine["net_sales"]), mine["gross_profit"], mine["margin_percent"], mine["own_only"]) == (
        800, None, None, True,
    )  # fmt: skip
    stranger = s.world.api(s.world.member("sales_representative"))
    assert D(s.ok(stranger.get("/dashboard"))["sales"]["net_sales"]) == 0


# --- Another organisation ---


def test_nothing_of_another_organisation_can_be_reached_or_used(s):
    other = Shop()
    for shop in (s, other):
        shop.terms()
    order, d, i = other.sold()
    q, note, p = other.quote(), other.credit(i, quantity=1), other.paid(5)
    rate = other.rate("STD", "10")
    ids = {
        "order_id": order["id"], "delivery_id": d["id"], "invoice_id": i["id"], "quotation_id": q["id"],
        "note_id": note["id"], "payment_id": p["id"], "customer_id": other.customer["id"], "list_id": other.list["id"],
        "rate_id": rate["id"],
    }  # fmt: skip
    bodies = {
        "allocate": {}, "approve": {"version": 1, "note": ""}, "deliver": {"delivered_on": TODAY.isoformat()},
        "dispatch": {}, "fiscal-reference": {"reference": "X-123"}, "merge": {"into_id": s.customer["id"]},
        "order": {"warehouse_id": s.w["id"]}, "prices": {"variant_id": s.variant["id"], "unit_code": "piece",
        "price": "1", "effective_from": TODAY.isoformat()}, "returns": {**WHY, "items": [
        {"delivery_item_id": d["items"][0]["id"], "quantity": "1"}]}, "send": {"version": 1}, "submit": {"version": 1},
        "terms": {"version": 0}, "{list_id}": {"name": "Mine"}, "reject": {"note": "No"},
    }  # fmt: skip
    line = {"items": [s.item()], "version": 1, "valid_until": TOMORROW, "warehouse_id": s.w["id"]}
    from app.main import app

    tried = 0
    for path, methods in app.openapi()["paths"].items():
        path = path.removeprefix("/api/v1")
        area = path.split("/")[1]
        sales = area in ("sales-orders", "deliveries", "invoices", "quotations", "credit-notes", "customer-payments",
                         "price-lists", "sales-tax-rates")  # fmt: skip
        if "{" not in path or not (sales or path.endswith(("/account", "/terms", "/merge", "/statement"))):
            continue
        for method in methods:
            last = path.split("/")[-1]
            body = (
                line
                if method == "put" and last in ("{order_id}", "{quotation_id}")
                else bodies.get(last, WHY)
            )
            sent = {} if method == "get" else {"json": body, "headers": key()}
            r = s.owner.request(method.upper(), path.format(**ids), **sent)
            assert r.status_code == 404, (method, path, r.status_code, r.text)
            tried += 1
    assert tried > 35
    assert s.new_order(customer=other.customer, api=s.owner, status=404)["code"] == "customer_not_found"
    assert s.new_order(warehouse=other.w, api=s.owner, status=404)["code"] == "warehouse_not_found"
    foreign = [{**s.item(), "variant_id": other.variant["id"]}]
    assert s.new_order(items=foreign, api=s.owner, status=404)["code"] == "variant_not_found"
    assert s.terms(price_list_id=other.list["id"], status=404)["code"] == "price_list_not_found"
    assert (
        s.paid(5, status=422, allocations=[{"invoice_id": i["id"], "amount": "1"}])["code"]
        == "invoice_not_open"
    )
    assert s.pick(order, status=404)["code"] == "sales_order_not_found"
    merge = s.owner.post(f"/customers/{s.customer['id']}/merge", {"into_id": other.customer["id"]})
    assert merge.json()["code"] == "customer_not_found"
    for path in ("sales-orders", "invoices", "quotations", "deliveries", "customer-payments", "credit-notes"):
        assert s.ok(s.owner.get(f"/{path}"))["items"] == []
    assert s.ok(s.owner.get("/receivables")) == [] and other.inv(i)["fiscal_reference"] is None
