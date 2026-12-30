"""Phase 7: the books. Every expected balance in this file is worked out by hand. Tax rates are made up."""

import random
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal as D
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.db import uow
from app.workers.celery_app import post_journals
from tests.integration.test_purchasing import TODAY, WHY, key
from tests.integration.test_sales import Shop, sql

FIRST = TODAY.replace(day=1)
LAST_MONTH = (FIRST - timedelta(days=1)).replace(day=1)
MONTH_BEFORE = (LAST_MONTH - timedelta(days=1)).replace(day=1)


class Books(Shop):
    """`books` enters, `owner` approves."""

    def __init__(self, start=True, **kw):
        super().__init__(**kw)
        self.terms()
        if start:
            self.ok(self.books.post("/accounting/start", {}), 201)

    @staticmethod
    def ok(r, status=200):
        """With `status=None` the test looks at the answer itself."""
        assert status is None or r.status_code == status, r.text
        return r.json() if r.content else None

    def post(self):
        b = self.ok(self.books.post("/accounting/post"))
        assert b["waiting"] == [], b["waiting"]
        return b

    def codes(self):
        return {a["code"]: a["id"] for a in self.ok(self.books.get("/accounts"))}

    def balances(self, checked=True):
        """{number of the account: debit less credit}, without those that are zero"""
        self.post()
        if checked:
            self.agree()
        rows = self.ok(self.books.get("/accounts"))
        return {a["code"]: D(a["balance"]) for a in rows if D(a["balance"])}

    def agree(self):
        c = self.ok(self.books.get("/reports/controls"))
        assert c["balanced"] and [r for r in c["rows"] if D(r["difference"])] == []

    def spend(self, net="500", tax="0", code="6000", status=201, api=None, **extra):
        body = {
            "account_id": self.codes()[code], "payee": "Mfano Properties", "description": "Rent of the store",
            "expense_on": TODAY.isoformat(), "net": net, "tax": tax, **extra,
        }  # fmt: skip
        return self.ok((api or self.books).post("/expenses", body, headers=key()), status)

    def rule(self, kind, row, action="approve", api=None, status=200, note=""):
        return self.ok((api or self.owner).post(f"/{kind}/{row['id']}/{action}", {"note": note}), status)

    def spent(self, *a, **kw):
        return self.rule("expenses", self.spend(*a, **kw))

    def settle(self, amount, code="1020", status=201, api=None, headers=None, **target):
        body = {
            "amount": str(amount), "money_account_id": self.codes()[code], "paid_on": TODAY.isoformat(),
            "reference": "TT-9", **target,
        }  # fmt: skip
        return self.ok((api or self.books).post("/disbursements", body, headers=headers or key()), status)

    def refund(self, payment, amount, code="1000", status=201, api=None, **extra):
        body = {
            "payment_id": payment["id"], "amount": str(amount), "money_account_id": self.codes()[code],
            "paid_on": TODAY.isoformat(), **WHY, **extra,
        }  # fmt: skip
        return self.ok((api or self.books).post("/customer-refunds", body, headers=key()), status)

    def journal(self, *lines, day=TODAY, status=201, api=None):
        codes = self.codes()
        body = {
            "entry_on": day.isoformat(), "description": "Made up for a test",
            "lines": [{"account_id": codes[c], "amount": str(a)} for c, a in lines],
        }  # fmt: skip
        return self.ok((api or self.books).post("/journals", body, headers=key()), status)

    def approved_journal(self, *lines, **kw):
        return self.rule("journals", self.journal(*lines, **kw))

    def month(self, month, action, status=204, api=None):
        body = WHY if action == "reopen" else {}
        r = (api or self.books).post(f"/fiscal-periods/{month.isoformat()}/{action}", body)
        assert r.status_code == status, r.text
        return r.json() if r.content else None

    def entries(self, **params):
        return self.ok(self.books.get("/journal-entries", params={"limit": 100, **params}))["items"]


@pytest.fixture
def b():
    return Books()


def dollar(s, rate, days_ago=0):
    day = (TODAY - timedelta(days=days_ago)).isoformat()
    body = {"currency": "USD", "rate": str(rate), "effective_on": day, "source": "test"}
    s.ok(s.owner.post("/exchange-rates", body), 201)


# --- By hand ---


def test_from_purchase_to_refund_by_hand():
    s = Books(tax=True)  # 100 pieces at 40 are in stock and not paid
    s.terms()
    assert s.balances() == {"1200": 4000, "2000": -4000}
    order = s.confirmed("10")
    delivery = s.sent(order)
    # The goods have left. Until the invoice they are neither stock nor cost.
    assert s.balances() == {"1200": 3600, "1210": 400, "2000": -4000}
    invoice = s.bill(order)
    # 10 x 100, 10 % tax
    assert s.balances() == {
        "1100": 1100, "1200": 3600, "2000": -4000, "2200": -100, "4000": -1000, "5000": 400,
    }  # fmt: skip
    payment = s.paid(1300)
    assert s.balances() == {
        "1000": 1300, "1200": 3600, "2000": -4000, "2100": -200, "2200": -100, "4000": -1000, "5000": 400,
    }  # fmt: skip
    # Two pieces come back and are credited: 200 and 20 tax. That money is free again.
    s.back(delivery, 2)
    s.decide(s.credit(invoice, quantity=2))
    # Paid back 150 of 200 + 220
    s.rule("customer-refunds", s.refund(payment, 150))
    # 1,500 of 4,000 to the supplier
    s.pay({"id": s.ok(s.books.get("/purchase-orders"))["items"][0]["id"]}, "1500", kind="balance")
    s.settle(300, "1010", expense_id=s.spent("500", "50")["id"])
    s.approved_journal(("1020", 10000), ("3000", -10000))
    s.take(1)  # Used by ourselves
    s.take(1, kind="damage")
    expected = {
        "1000": 1150, "1010": -300, "1020": 8500, "1200": 3600, "1300": 50, "2000": -2500, "2050": -250,
        "2100": -270, "2200": -80, "3000": -10000, "4000": -1000, "4010": 200, "5000": 320, "5010": 40,
        "6000": 500, "6090": 40,
    }  # fmt: skip
    assert s.balances() == expected
    assert sum(expected.values()) == 0

    p = s.ok(s.books.get("/reports/profit-and-loss"))
    names = ("net_sales", "cost_of_goods", "gross_profit", "operating_expenses", "operating_profit", "result")
    assert [D(p[k]) for k in names] == [800, 360, 440, 540, -100, -100]
    assert D(p["gross_margin_percent"]) == 55
    sheet = s.ok(s.books.get("/reports/balance-sheet"))
    # 1150 - 300 + 8500 + 3600 + 50; 2500 + 250 + 270 + 80; 10000 - 100
    totals = [D(sheet[k]) for k in ("total_assets", "total_liabilities", "total_equity", "this_year")]
    assert totals == [13000, 3100, 9900, -100]
    cash = s.ok(s.books.get("/reports/cash-flow"))
    assert (D(cash["opening"]), D(cash["closing"])) == (0, 9350)
    # Customers 1300 - 150, supplier 1500, expense 300; capital 10000
    assert {g["name"]: D(g["total"]) for g in cash["groups"]} == {
        "operating": -650, "investing": 0, "financing": 10000,
    }  # fmt: skip
    tax = s.ok(s.books.get("/reports/tax"))
    assert [(r["code"], D(r["percent"]), D(r["net"]), D(r["tax"])) for r in tax["sales"]] == [
        ("STD", 10, 800, 80)
    ]
    assert (D(tax["collected"]), D(tax["to_claim"]), D(tax["difference"])) == (80, 50, 30)
    assert tax["documents_without_reference"] == 2
    trial = s.ok(s.books.get("/reports/trial-balance"))
    assert trial["debit"] == trial["credit"]
    assert {r["code"]: D(r["closing"]) for r in trial["rows"] if D(r["closing"])} == expected
    ledger = s.ok(s.books.get(f"/accounts/{s.codes()['1000']}/ledger"))
    assert [D(x["balance"]) for x in ledger["lines"]] == [1300, 1150] and D(ledger["closing"]) == 1150


def test_an_import_in_dollars_by_hand():
    """The order of test_purchasing.test_landed_cost_end_to_end_by_hand, up to the last payment."""
    s = Books(stock=())
    dollar(s, 130, 30)
    other = s.make_variant("MF-9")
    usd = s.approved(
        items=[s.line(unit_code="carton", quantity="2", price="100")], currency="USD", discount="20"
    )
    kes = s.approved(items=[s.line(other, quantity="100", price="66")])
    ship = s.arrive(s.shipment([(usd, "400", {"weight_kg": "300"}), (kes, "100", {"weight_kg": "100"})]))
    s.pay(usd, "100", exchange_rate="120")
    s.cost(ship, "freight", "4000", allocation="weight")
    duty = s.cost(ship, "duty", "30", currency="USD", exchange_rate="100")
    s.cost(ship, "vat", "5000", recoverable=True)
    s.receive(usd, "400", rejected="8", shipment_id=ship["id"])
    s.receive(kes, "100", shipment_id=ship["id"])
    # 392 of 400 pieces were accepted: 180 USD x 0.98 = 176.40 USD x 130 = 22,932. Paid 100 USD x 120.
    before = s.balances()
    assert (before["2000"], before["1020"]) == (-(22932 + 6600 - 12000), -12000)
    assert before["1300"] == 5000 and before["2050"] == -(4000 + 3000 + 5000)
    landed = s.submit(ship, note="Some water damage")
    s.ok(s.books.post(f"/landed-costs/{landed['id']}/approve"))
    # The stock is worth 37,000, for which 22,932 + 6,600 + 4,000 + 3,000 = 36,532 are owed.
    # The 468 are the refused goods, which the stock carries and nobody charges.
    now_ = s.balances()
    assert (now_["1200"], now_.get("2010"), now_["5020"]) == (37000, None, -468)
    # The rest at 135: 76.40 x 135 = 10,314. Owed were 22,932, paid are 22,314.
    s.pay(usd, "76.40", kind="balance", exchange_rate="135")
    # The duty at 110 instead of 100: 300 more
    cost_id = duty["id"]
    assert s.settle(31, cost_id=cost_id, exchange_rate="110", status=409)["code"] == "overpayment"
    s.settle(10, cost_id=cost_id, exchange_rate="110")
    s.settle(20, cost_id=cost_id, exchange_rate="110")
    done = s.balances()
    assert done["2000"] == -6600 and done["7000"] == 300 - 618
    assert done["2050"] == -(4000 + 5000)
    assert done["1020"] == -(12000 + 10314 + 3300)
    # A late bill of 392 for the 392 pieces, of which all are still here
    s.ok(s.books.post(f"/shipments/{ship['id']}/costing/reopen", WHY))
    s.cost(ship, "clearance", "392", order_id=usd["id"])
    late = s.submit(ship, note="Late clearance invoice")
    s.ok(s.books.post(f"/landed-costs/{late['id']}/approve"))
    end = s.balances()
    assert (end["1200"], end.get("2010"), end["5020"]) == (37392, None, -468)
    s.balanced()


def test_refused_goods_written_off_are_a_loss():
    s = Books(stock=())
    order = s.approved(items=[s.line(quantity="100", price="50")])
    ship = s.arrive(s.shipment([(order, "100", {})]))
    s.receive(order, "100", rejected="10", shipment_id=ship["id"])
    landed = s.submit(ship, treatment="expense", note="Ten were broken")
    s.ok(s.books.post(f"/landed-costs/{landed['id']}/approve"))
    # 90 x 50 in stock and owed. The ten broken ones: 500 of loss, which the supplier does not charge.
    assert s.balances() == {"1200": 4500, "2000": -4500, "5010": 500, "5020": -500}


def test_a_changed_price_and_a_voided_receipt(b):
    order = b.approved(items=[b.line(quantity="50", price="40")], incoterm="LOCAL")
    receipt = b.receive(order, "20")
    b.pay(order, "500")
    assert b.balances() == {"1020": -500, "1200": 4800, "2000": -4300}
    a = b.act(order, "amend", **WHY)
    body = {k: a[k] for k in ("currency", "incoterm", "named_place", "version")}
    line = b.line(id=a["items"][0]["id"], quantity="50", price="44")
    b.ok(b.buyer.put(f"/purchase-orders/{order['id']}", {**body, "items": [line]}))
    b.act(order, "submit")
    b.act(order, "approve", b.owner)
    now_ = b.balances()
    assert now_["2000"] == -4300 - 20 * 4  # 4 more for each of the 20 that are here
    assert now_["1200"] + now_.get("5020", 0) + now_.get("5000", 0) == 4880
    b.ok(b.store.post(f"/receipts/{receipt['id']}/void", WHY))
    # Nothing of the order is here any more. The supplier has 500 of ours.
    assert b.balances() == {"1020": -500, "1200": 4000, "2000": -4000 + 500}


def test_what_the_books_depend_on_cannot_change_underneath(b):
    order = b.approved(items=[b.line(quantity="10", price="1")])
    ship = b.arrive(b.shipment([(order, "10", {})]))
    cost = b.cost(ship, "freight", "500")
    paid = b.settle(100, cost_id=cost["id"])
    url = f"/shipments/{ship['id']}/costs/{cost['id']}/void"
    assert b.ok(b.buyer.post(url, WHY), 409)["code"] == "cost_paid"
    b.ok(b.books.post(f"/disbursements/{paid['id']}/reverse", WHY))
    b.ok(b.buyer.post(url, WHY), None)
    assert b.balances() == {"1200": 4000, "2000": -4000}
    b.receive(order, "4", shipment_id=ship["id"])
    a = b.act(order, "amend", **WHY)
    body = {k: a[k] for k in ("incoterm", "named_place", "version")}
    lines = [b.line(id=a["items"][0]["id"], quantity="10", price="1")]
    r = b.buyer.put(f"/purchase-orders/{order['id']}", {**body, "currency": "USD", "items": lines})
    assert r.json()["code"] == "currency_in_use"
    version = b.ok(b.owner.get("/tenants/current"))["version"]
    r = b.owner.patch("/tenants/current", {"base_currency": "USD", "version": version})
    assert r.json()["code"] == "base_currency_in_use"


def test_a_supplier_credit_note_lowers_what_is_owed_without_money(b):
    order = b.approved(items=[b.line(quantity="10", price="100")], incoterm="LOCAL")
    b.receive(order, "10")
    b.pay(order, "200", kind="credit")
    assert b.balances() == {"1200": 5000, "2000": -4800, "5020": -200}
    assert b.pay(order, "801", kind="balance", status=409)["code"] == "overpayment"
    b.pay(order, "800", kind="balance")
    assert b.balances() == {"1020": -800, "1200": 5000, "2000": -4000, "5020": -200}


def test_money_paid_before_the_goods_come_is_no_smaller_debt(b):
    order = b.approved(items=[b.line(quantity="10", price="100")])
    b.pay(order, "300")
    b.post()
    s = b.ok(b.books.get("/reports/balance-sheet"))
    assert {x["account"]: D(x["amount"]) for x in s["assets"]} == {
        "Bank": -300, "Goods in stock": 4000, "Paid in advance to suppliers": 300,
    }  # fmt: skip
    assert {x["account"]: D(x["amount"]) for x in s["liabilities"]} == {"Owed to suppliers": 4000}
    assert D(s["total_assets"]) == D(s["total_liabilities"]) + D(s["total_equity"])
    b.pay({"id": b.ok(b.books.get("/purchase-orders"))["items"][-1]["id"]}, "3700", kind="balance")
    b.post()
    s = b.ok(b.books.get("/reports/balance-sheet"))
    assert [D(x["amount"]) for x in s["liabilities"]] == [300]  # The rest of the first order


def test_corrections_leave_nothing_behind(b):
    before = b.balances()
    _, _, invoice = b.sold("10")
    p = b.paid(400)
    b.ok(b.books.post(f"/customer-payments/{p['id']}/reverse", WHY))
    e = b.spent()
    d = b.settle(200, expense_id=e["id"])
    assert b.ok(b.owner.post(f"/expenses/{e['id']}/void", WHY), 409)["code"] == "expense_paid"
    b.ok(b.books.post(f"/disbursements/{d['id']}/reverse", WHY))
    assert b.ok(b.books.post(f"/disbursements/{d['id']}/reverse", WHY), 409)["code"] == "invalid_transition"
    b.ok(b.owner.post(f"/expenses/{e['id']}/void", WHY))
    j = b.approved_journal(("1000", 70), ("2300", -70))
    b.post()
    entry = next(x for x in b.entries(source_id=j["id"]))
    r = b.ok(
        b.books.post(f"/journal-entries/{entry['id']}/reverse", {**WHY, "entry_on": TODAY.isoformat()}), 201
    )
    again = b.books.post(f"/journal-entries/{entry['id']}/reverse", {**WHY, "entry_on": TODAY.isoformat()})
    assert again.json()["code"] == "already_reversed"
    b.rule("journals", r)
    assert b.balances() == {**before, "1100": 1000, "1200": 3600, "4000": -1000, "5000": 400}
    assert D(b.inv(invoice)["open"]) == 1000
    other = next(x for x in b.entries() if x["source_kind"] == "invoice")
    r = b.books.post(f"/journal-entries/{other['id']}/reverse", {**WHY, "entry_on": TODAY.isoformat()})
    assert r.json()["code"] == "entry_from_record"


@pytest.mark.parametrize("seed", range(6))
def test_the_books_agree_with_the_records_after_anything(seed):
    """A random mixture, half of it before the books were started. Every control account must equal its records."""
    rnd = random.Random(seed)
    s = Books(
        start=False,
        tax=True,
        method=rnd.choice(["fifo", "weighted_average"]),
        stock=((60, "33.33"), (70, "41.07")),
    )
    s.terms(limit="10000000")
    dollar(s, "129.37", 40)
    sales, payments, orders = [], [], []

    def sell():
        order = s.confirmed(str(rnd.randint(1, 9)), unit_price=str(rnd.randint(10000, 19999) / 100))
        delivery = s.sent(order)
        sales.append((delivery, s.bill(order) if rnd.random() < 0.8 else None))

    def come_back():
        if sales:
            delivery, invoice = rnd.choice(sales)
            s.back(delivery, 1, status=None)
            if invoice:
                note = s.credit(invoice, status=None, quantity=1)
                if "id" in note:
                    s.decide(note, rnd.choice(["approve", "approve", "reject"]), note_="Because", status=None)

    def money_in():
        payments.append(s.paid(rnd.randint(1, 90000) / 100, method="mpesa", reference=f"SFAKE{rnd.random()}"))

    def money_back():
        if payments:
            p = rnd.choice(payments)
            if rnd.random() < 0.5 and s.started:
                r = s.refund(p, rnd.randint(1, 3000) / 100, status=None)
                if "id" in r:
                    s.rule("customer-refunds", r, status=None)
            else:
                s.books.post(f"/customer-payments/{p['id']}/reverse", WHY)

    def buy():
        currency = rnd.choice(["KES", "USD"])
        price = str(rnd.randint(1000, 5000) / 100) if currency == "KES" else "0.37"
        order = s.approved(items=[s.line(quantity="30", price=price)], incoterm="LOCAL", currency=currency)
        r = s.receive(order, str(rnd.randint(5, 30)), rejected=str(rnd.choice([0, 3])))
        orders.append((order, r))

    def pay_supplier():
        if orders:
            order, _ = rnd.choice(orders)
            kind = rnd.choice(["balance", "credit"])
            left = s.order(order)["balance"]
            amount = rnd.choice([left, "1.11"])
            s.pay(order, amount, kind=kind, status=None, exchange_rate=str(rnd.randint(110, 140)))

    def undo_receipt():
        if orders:
            s.store.post(f"/receipts/{rnd.choice(orders)[1]['id']}/void", WHY)

    def lose():
        s.take(1, kind=rnd.choice(["damage", "internal_use", "loss"]))

    def expense():
        if s.started:
            e = s.spent(str(rnd.randint(1, 9999) / 100), "1.23")
            if rnd.random() < 0.7:
                d = s.settle("1.01", expense_id=e["id"], status=None)
                if "id" in d and rnd.random() < 0.4:
                    s.books.post(f"/disbursements/{d['id']}/reverse", WHY)

    s.started = False
    steps = [sell, sell, sell, come_back, money_in, money_in, money_back, buy, pay_supplier, pay_supplier,
             undo_receipt, lose, expense]  # fmt: skip
    for n in range(36):
        if n == 14:
            s.ok(s.books.post("/accounting/start", {}), 201)
            s.started = True
        rnd.choice(steps)()
        if s.started and n % 5 == 0:
            s.balances()
    # Goods that were received and booked have no open clearing once their order is not a shipment
    assert abs(s.balances().get("2010", D(0))) < 1
    s.balanced()


# --- Posting ---


def test_each_record_is_posted_once_whoever_asks():
    s = Books()
    for _ in range(3):
        s.sold("2")
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda _: s.books.post("/accounting/post").status_code, range(6)))
    assert set(got) == {200}
    entries = s.entries()
    assert sorted(e["number"] for e in entries) == list(range(1, len(entries) + 1))
    assert len({(e["source_kind"], e["source_id"]) for e in entries}) == len(entries)
    post_journals()  # The worker
    assert len(s.entries()) == len(entries)
    s.sold("1")
    post_journals()
    assert len(s.entries()) == len(entries) + 2  # Goods left; invoice with its cost
    s.agree()


def test_a_missing_rate_holds_one_record_back_and_no_other(b):
    order = b.approved(items=[b.line(quantity="10", price="1")], currency="USD")
    ship = b.arrive(b.shipment([(order, "10", {})]))
    receipt = b.receive(order, "10", shipment_id=ship["id"])
    b.sold("1")
    r = b.ok(b.books.post("/accounting/post"))
    assert r["waiting"] == [{"number": receipt["number"], "problem": "exchange_rate_missing"}]
    kinds = {e["source_kind"] for e in b.entries()}
    assert "invoice" in kinds and len([e for e in b.entries() if e["source_kind"] == "goods_owed"]) == 1
    dollar(b, 130, 1)
    assert b.balances()["2000"] == -4000 - 1300


def test_the_database_refuses_entries_that_do_not_balance_or_change(b):
    b.post()
    codes = b.codes()
    t = b.world.tenant_id

    def write(lines, day=TODAY, line_day=None):
        with uow("app", tenant_id=t) as db:
            entry = uuid4()
            db.execute(
                text(
                    "INSERT INTO journal_entries (id, tenant_id, number, posted_on, source_date, source_kind,"
                    " source_id, source_number, description)"
                    " VALUES (:i, :t, 999, :d, :d, 'manual', :i, 'X', 'X')"
                ),
                {"i": entry, "t": t, "d": day},
            )
            for code, debit, credit in lines:
                db.execute(
                    text(
                        "INSERT INTO journal_lines (id, tenant_id, entry_id, account_id, posted_on, debit, credit)"
                        " VALUES (:i, :t, :e, :a, :d, :x, :y)"
                    ),
                    {"i": uuid4(), "t": t, "e": entry, "a": codes[code], "d": line_day or day, "x": debit,
                     "y": credit},
                )  # fmt: skip

    for bad in ([("1000", 5, 0), ("3000", 0, 4)], [("1000", 5, 0)], []):
        with pytest.raises(Exception, match="does not balance"):
            write(bad)
    good = [("1000", 5, 0), ("3000", 0, 5)]
    with pytest.raises(Exception, match="does not balance"):
        write(good, line_day=TODAY - timedelta(days=1))
    for statement in (
        "UPDATE journal_lines SET debit = 1", "DELETE FROM journal_lines", "UPDATE journal_entries SET number = 1",
        "DELETE FROM journal_entries", "UPDATE bank_lines SET amount = 1", "DELETE FROM accounts",
        "UPDATE accounts SET is_control = false", "UPDATE expenses SET net = 1",
    ):  # fmt: skip
        with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=t) as db:
            db.execute(text(statement))


# --- Months ---


def older(s, day):
    """A made-up history: an expense of an earlier month."""
    return s.spent("100", payee=f"Landlord {uuid4().hex[:6]}", expense_on=day.isoformat())


def test_months_close_in_order_and_stay_closed():
    s = Books(stock=())
    older(s, MONTH_BEFORE)
    s.post()
    months = s.ok(s.books.get("/fiscal-periods"))
    assert [(m["month"], m["can_close"]) for m in months] == [
        (FIRST.isoformat(), False), (LAST_MONTH.isoformat(), False), (MONTH_BEFORE.isoformat(), True),
    ]  # fmt: skip
    assert s.month(LAST_MONTH, "close", 409)["code"] == "month_out_of_order"
    assert s.month(MONTH_BEFORE, "reopen", 409)["code"] == "month_out_of_order"
    waiting = s.spend(expense_on=MONTH_BEFORE.isoformat())
    assert s.month(MONTH_BEFORE, "close", 409)["code"] == "undecided_records"
    s.rule("expenses", waiting, "reject", note="Not ours")
    s.month(MONTH_BEFORE, "close")
    s.month(LAST_MONTH, "close")
    assert s.month(FIRST, "close", 409)["code"] == "month_not_over"
    # A bill of the closed month arrives late. It counts on the first open day and keeps its own date.
    late = older(s, MONTH_BEFORE)
    s.post()
    entry = s.entries(source_id=late["id"])[0]
    assert (entry["posted_on"], entry["source_date"]) == (FIRST.isoformat(), MONTH_BEFORE.isoformat())
    s.agree()
    with pytest.raises(Exception, match="month is closed"), uow("app", tenant_id=s.world.tenant_id) as db:
        db.execute(
            text(
                "INSERT INTO journal_entries (id, tenant_id, number, posted_on, source_date, source_kind,"
                " source_id, source_number, description) VALUES (:i, :t, 99, :d, :d, 'x', :i, 'X', 'X')"
            ),
            {"i": uuid4(), "t": s.world.tenant_id, "d": LAST_MONTH},
        )
    assert s.month(MONTH_BEFORE, "reopen", 409)["code"] == "month_out_of_order"
    s.month(LAST_MONTH, "reopen")
    s.month(MONTH_BEFORE, "reopen")
    assert s.ok(s.books.get("/accounting"))["open_from"] is None
    assert {m["status"] for m in s.ok(s.books.get("/fiscal-periods"))} == {"open"}
    s.month(MONTH_BEFORE, "close")


def test_a_month_is_not_closed_while_records_wait(b):
    order = b.approved(items=[b.line(quantity="10", price="1")], currency="USD")
    ship = b.arrive(b.shipment([(order, "10", {})]))
    b.receive(order, "10", shipment_id=ship["id"])
    older(b, LAST_MONTH)
    assert b.month(LAST_MONTH, "close", 409)["code"] == "records_waiting"


# --- By hand entries, expenses, refunds ---


def test_journals_need_a_second_person_and_leave_control_accounts_alone(b):
    j = b.journal(("1000", 10), ("3000", -10), api=b.owner)
    assert b.rule("journals", j, status=403)["code"] == "self_approval"
    assert "3000" not in b.balances()
    assert b.rule("journals", j, "reject", api=b.books, status=422)["code"] == "reason_required"
    b.rule("journals", j, api=b.books)
    assert b.balances()["3000"] == -10
    assert b.rule("journals", j, api=b.books, status=409)["code"] == "invalid_transition"
    assert b.journal(("1100", 10), ("3000", -10), status=409)["code"] == "control_account"
    assert b.journal(("1000", 10), ("3000", -9), status=422)
    tomorrow = TODAY + timedelta(days=1)
    assert b.journal(("1000", 1), ("3000", -1), day=tomorrow, status=422)["code"] == "future_date"
    with pytest.raises(Exception, match="other_person"):
        sql(b, "UPDATE manual_journals SET decided_by = created_by WHERE true")


def test_expenses(b):
    assert b.spend(code="1100", status=422)["code"] == "not_a_cost_account"
    assert b.spend(code="1020", status=422)["code"] == "not_a_cost_account"
    assert b.spend(code="4000", status=422)["code"] == "not_a_cost_account"
    e = b.spend(reference="INV 5")
    assert b.spend(reference="inv 5", status=409)["code"] == "duplicate_expense"
    assert b.rule("expenses", e, api=b.books, status=403)["code"] == "self_approval"
    assert b.settle(1, expense_id=e["id"], status=409)["code"] == "invalid_transition"
    b.rule("expenses", e, "reject", note="Wrong amount")
    e = b.spent("100", "16", reference="INV 5")
    assert b.settle("116.01", expense_id=e["id"], status=409)["code"] == "overpayment"
    k = key()
    first = b.settle("16", expense_id=e["id"], headers=k)
    assert b.settle("16", expense_id=e["id"], headers=k)["id"] == first["id"]
    owed = [x for x in b.ok(b.books.get("/payables")) if x["kind"] == "expense"]
    assert [(x["number"], D(x["open"])) for x in owed] == [(e["number"], 100)]
    future = (TODAY + timedelta(days=1)).isoformat()
    assert b.spend(expense_on=future, status=422)["code"] == "future_date"
    assert b.spend(due_on="2000-01-01", status=422)["code"] == "due_before_expense"


def test_costs_that_cannot_be_paid(b):
    order = b.approved(items=[b.line(quantity="10", price="1")])
    ship = b.arrive(b.shipment([(order, "10", {})]))
    missing = str(uuid4())
    assert b.settle(1, cost_id=missing, status=404)["code"] == "cost_not_found"
    assert b.ok(b.books.post(f"/disbursements/{missing}/reverse", WHY), 404)["code"] == "payment_not_found"
    guess = b.cost(ship, "freight", "10", stage="estimate")
    assert b.settle(1, cost_id=guess["id"], status=409)["code"] == "invalid_transition"
    duty = b.cost(ship, "duty", "30", currency="USD", exchange_rate="100")
    assert b.settle(30, cost_id=duty["id"], status=422)["code"] == "exchange_rate_required"
    r = b.settle("0.01", cost_id=duty["id"], exchange_rate="0.1", status=422)
    assert r["code"] == "amount_too_small"
    assert D(b.settle(30, cost_id=duty["id"], exchange_rate="110")["base_amount"]) == 3300


def test_people_see_their_own_expenses(b):
    mine = b.spend(api=b.rep)
    b.spend(reference="other")
    assert [e["id"] for e in b.ok(b.rep.get("/expenses"))["items"]] == [mine["id"]]
    assert len(b.ok(b.books.get("/expenses"))["items"]) == 2
    assert all(a["balance"] is None for a in b.ok(b.rep.get("/accounts")))
    assert b.rep.get("/reports/balance-sheet").status_code == 403
    assert b.rep.get("/payables").status_code == 403


def test_refunds_only_of_money_that_is_free(b):
    b.sold("10")
    p = b.paid(1200)
    assert b.refund(p, 201, status=409)["code"] == "refund_too_high"
    r = b.refund(p, 150)
    assert b.refund(p, 51, status=409)["code"] == "refund_too_high"  # The first one still waits
    assert b.rule("customer-refunds", r, api=b.books, status=403)["code"] == "self_approval"
    assert "2100" in b.balances() and b.balances()["2100"] == -200
    b.rule("customer-refunds", r)
    assert (b.balances()["2100"], b.balances()["1000"]) == (-50, 1050)
    assert b.account()["balance"] == -50
    r = b.books.post(f"/customer-payments/{p['id']}/reverse", WHY)
    assert r.json()["code"] == "payment_refunded"
    lines = b.ok(b.books.get(f"/customers/{b.customer['id']}/statement"))["lines"]
    assert [x["kind"] for x in lines].count("refund") == 1


def test_money_used_for_an_invoice_meanwhile_is_not_paid_back(b):
    p = b.paid(500)
    r = b.refund(p, 500)
    b.sold("3")
    assert b.rule("customer-refunds", r, status=409)["code"] == "refund_too_high"
    b.rule("customer-refunds", r, "reject", note="Used for an invoice")


def test_two_refunds_or_payments_at_once(b):
    p = b.paid(100)
    with ThreadPoolExecutor(4) as pool:
        got = [r.get("code", "ok") for r in pool.map(lambda _: b.refund(p, 60, status=None), range(4))]
    assert sorted(got) == ["ok"] + ["refund_too_high"] * 3
    e = b.spent("100")
    with ThreadPoolExecutor(4) as pool:
        got = [
            r.get("code", "ok")
            for r in pool.map(lambda _: b.settle(60, expense_id=e["id"], status=None), range(4))
        ]
    assert sorted(got) == ["ok"] + ["overpayment"] * 3


# --- Accounts ---


def test_accounts(b):
    body = {"code": "1021", "name": "Second bank", "type": "asset", "is_money": True}
    second = b.ok(b.books.post("/accounts", body), 201)
    assert b.books.post("/accounts", body).json()["code"] == "code_taken"
    assert b.books.post("/accounts", {**body, "code": "1022", "type": "income"}).status_code == 422
    assert (
        b.books.patch(f"/accounts/{b.codes()['1020']}", {"is_active": False}).json()["code"]
        == "account_needed"
    )
    b.approved_journal(("1021", 5), ("3000", -5))
    b.post()
    url = f"/accounts/{second['id']}"
    assert b.books.patch(url, {"is_active": False}).json()["code"] == "account_has_balance"
    b.approved_journal(("1021", -5), ("3000", 5))
    b.post()
    assert b.ok(b.books.patch(url, {"is_active": False, "name": "Closed bank"}))["is_active"] is False
    assert b.journal(("1021", 5), ("3000", -5), status=409)["code"] == "account_inactive"
    r = b.settle(1, "1021", expense_id=b.spent("5")["id"], status=422)
    assert r["code"] == "not_a_money_account"
    assert b.books.post("/accounting/start", {}).json()["code"] == "accounting_started"


def test_payments_go_to_the_account_that_was_chosen(b):
    second = b.ok(
        b.books.post("/accounts", {"code": "1021", "name": "Second bank", "type": "asset", "is_money": True}),
        201,
    )
    b.paid(70, method="bank", reference="A1", money_account_id=second["id"])
    b.paid(30, method="bank", reference="A2")
    now_ = b.balances()
    assert (now_["1021"], now_["1020"]) == (70, 30)
    r = b.paid(1, money_account_id=b.codes()["1200"], status=422)
    assert r["code"] == "not_a_money_account"


def test_without_books_nothing_changes():
    s = Books(start=False)
    s.sold("1")
    s.paid(10)
    assert s.ok(s.books.get("/accounting"))["started"] is False
    assert s.books.get("/reports/profit-and-loss").json()["code"] == "accounting_not_started"
    assert s.books.post("/accounting/post").json()["code"] == "accounting_not_started"
    post_journals()
    assert s.ok(s.books.get("/accounts")) == []
    lines = [{"account_id": str(uuid4()), "amount": a} for a in ("1", "-1")]
    body = {"entry_on": TODAY.isoformat(), "description": "Too early", "lines": lines}
    assert s.ok(s.books.post("/journals", body, headers=key()), 409)["code"] == "accounting_not_started"


# --- Bank ---


def statement(s, text_, code="1020", status=200, **extra):
    body = {
        "account_id": s.codes()[code], "content": text_, "date_column": 0, "date_format": "ymd",
        "amount_column": 2, "reference_column": 1, "balance_column": 3, **extra,
    }  # fmt: skip
    return s.ok(s.books.post("/bank-statements", body), status)


def test_bank_statement_by_hand(b):
    d = TODAY.isoformat()
    b.paid(500, method="bank", reference="FT1")
    b.paid(120, method="bank", reference="FT2")
    b.paid(80, method="bank", reference="FT3")
    b.paid(40, method="bank", reference="NOTYET")
    e = b.spent("30", payee="Bank", code="6050")
    b.settle(30, expense_id=e["id"])
    b.post()
    csv = f'Date,Ref,Amount,Balance\n{d},ft1,500.00,500.00\n{d},DEPOSIT,200.00,700.00\n{d},CHG,-30.00,670.00\n{d},FEE,-5.00,"665.00"\n'
    r = statement(b, csv)
    assert r == {"added": 4, "known": 0, "matched": 1}
    assert statement(b, csv) == {"added": 0, "known": 4, "matched": 0}
    account = b.codes()["1020"]
    lines = {x["reference"]: x for x in b.ok(b.books.get("/bank-lines", params={"account_id": account}))}
    assert set(lines) == {"DEPOSIT", "CHG", "FEE"}
    assert len(lines["CHG"]["suggestions"]) == 1 and lines["FEE"]["suggestions"] == []

    def match(ref, ids, status=204):
        r = b.books.post(f"/bank-lines/{lines[ref]['id']}/match", {"journal_line_ids": ids})
        assert r.status_code == status, r.text
        return r.json() if r.content else None

    match("CHG", [lines["CHG"]["suggestions"][0]["id"]])
    p = b.ok(b.books.get("/bank-position", params={"account_id": account}))
    # Books 500 + 120 + 80 + 40 - 30 = 710. Statement 665 = 710 - 240 (not on it) + 195 (not in the books)
    keys = ("book_balance", "statement_balance", "only_in_books", "only_on_statement", "unexplained")
    assert [D(p[k]) for k in keys] == [710, 665, 240, 195, 0]
    open_ = {D(x["amount"]): x["id"] for x in p["open_book_lines"]}
    assert match("DEPOSIT", [open_[120]], 409)["code"] == "amounts_differ"
    match("DEPOSIT", [open_[120], open_[80]])  # Two payments, one deposit
    assert match("DEPOSIT", [open_[40]], 409)["code"] == "already_matched"
    assert match("FEE", [open_[80]], 409)["code"] == "already_matched"
    p = b.ok(b.books.get("/bank-position", params={"account_id": account}))
    assert [D(p[k]) for k in keys] == [710, 665, 40, -5, 0]
    url = f"/bank-lines/{lines['DEPOSIT']['id']}/unmatch"
    assert b.books.post(url).status_code == 204
    assert b.books.post(url).json()["code"] == "not_matched"
    b.agree()


def test_statements_with_two_columns_and_equal_lines(b):
    d = f"{TODAY:%d/%m/%Y}"
    text_ = f"{d};1,000.00;;x\n{d};1,000.00;;x\n{d};;(250.50);y\n;;;\n"
    extra = {"delimiter": ";", "skip_rows": 0, "date_format": "dmy", "amount_column": None, "in_column": 1,
             "out_column": 2, "reference_column": None, "balance_column": None, "description_column": 3}  # fmt: skip
    assert statement(b, text_, **extra)["added"] == 3  # Two equal lines are two payments
    assert statement(b, text_, **extra)["known"] == 3
    rows = b.ok(b.books.get("/bank-lines", params={"account_id": b.codes()["1020"], "open_only": False}))
    assert sorted(D(r["amount"]) for r in rows) == [D("-250.5"), 1000, 1000]


@pytest.mark.parametrize(
    ("content", "code"),
    [("h\n2026-01-01,a,xx,1", "invalid_statement"), ("h\n31.12.26,a,1,1", "invalid_statement"),
     ("h\n2026-01-01,a", "invalid_statement"), ("h\n", "statement_empty"), ("h\n2026-01-01,a,1.234,1", "invalid_statement"),
     ("h\n2026-01-01,a,1e99,1", "invalid_statement"), ("h\n2026-01-01,a,NaN,1", "invalid_statement")],
)  # fmt: skip
def test_bad_statements(b, content, code):
    assert statement(b, content, status=422)["code"] == code


def test_a_statement_belongs_to_a_money_account(b):
    assert statement(b, "2026-01-01,a,1,1\n" * 5002, status=422)["code"] == "statement_too_long"
    url = f"/bank-lines/{uuid4()}"
    assert b.books.post(f"{url}/unmatch").json()["code"] == "bank_line_not_found"
    r = b.books.post(f"{url}/match", {"journal_line_ids": [str(uuid4())]})
    assert r.json()["code"] == "bank_line_not_found"
    assert statement(b, "h\n2026-01-01,a,1,1", code="1200", status=422)["code"] == "not_a_money_account"


# --- Reports and access ---


def test_the_result_of_earlier_years_and_periods(b):
    assert b.books.get("/reports/profit-and-loss", params={"from_day": "2020-01-01"}).status_code == 422
    bad = {"from_day": TODAY.isoformat(), "to_day": LAST_MONTH.isoformat()}
    assert b.books.get("/reports/cash-flow", params=bad).json()["code"] == "invalid_period"
    last_year = date(TODAY.year - 1, 12, 31)
    older(b, last_year)
    older(b, LAST_MONTH)
    b.spent("30")
    b.post()
    sheet = b.ok(b.books.get("/reports/balance-sheet"))
    this = 130 if LAST_MONTH.year == TODAY.year else 30
    assert (D(sheet["earlier_results"]), D(sheet["this_year"])) == (-(230 - this), -this)
    end = (FIRST - timedelta(days=1)).isoformat()
    p = b.ok(
        b.books.get("/reports/profit-and-loss", params={"from_day": LAST_MONTH.isoformat(), "to_day": end})
    )
    assert D(p["operating_expenses"]) >= 100 and p["before"] is not None


def test_a_ledger_that_is_too_long_is_not_cut_silently(b, monkeypatch):
    b.paid(1)
    b.paid(2)
    b.post()
    url = f"/accounts/{b.codes()['1000']}/ledger"
    assert len(b.ok(b.books.get(url))["lines"]) == 2
    monkeypatch.setattr("app.domains.accounting.reports.MAX_LINES", 1)
    assert b.books.get(url).json()["code"] == "period_too_long"
    monkeypatch.setattr("app.domains.accounting.reports.MAX_EXPORT", 1)
    assert b.books.get("/reports/journal/export").json()["code"] == "period_too_long"


def test_results_of_a_branch(b):
    branch = b.ok(b.owner.post("/branches", {"code": "MSA", "name": "Mombasa"}), 201)
    b.spent("70", branch_id=branch["id"])
    b.spent("30", payee="Other")
    b.post()
    p = b.ok(b.books.get("/reports/profit-and-loss", params={"branch_id": branch["id"]}))
    assert D(p["operating_expenses"]) == 70
    assert b.spend(branch_id=str(uuid4()), status=404)["code"] == "branch_not_found"


def test_export_is_audited_and_safe(b):
    b.spent("5", payee="=cmd()", description="=1+1")
    b.post()
    r = b.books.get("/reports/journal/export")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "=cmd()" in r.text and ",=" not in r.text
    actions = [e["action"] for e in b.ok(b.owner.get("/audit-events"))["items"]]
    assert "journal.exported" in actions
    assert b.rep.get("/reports/journal/export").status_code == 403


def test_other_organisations_see_and_use_nothing(b):
    other = Books()
    e = b.spent()
    j = b.journal(("1000", 1), ("3000", -1))
    p = b.paid(50)
    r = b.refund(p, 10)
    b.post()
    entry, account = b.entries()[0], b.codes()["1020"]
    api, boss = other.books, other.owner
    for call in (
        lambda: api.get(f"/accounts/{account}/ledger"),
        lambda: api.patch(f"/accounts/{account}", {"name": "Mine"}),
        lambda: api.post(f"/journal-entries/{entry['id']}/reverse", {**WHY, "entry_on": TODAY.isoformat()}),
        lambda: boss.post(f"/journals/{j['id']}/approve", {}),
        lambda: boss.post(f"/expenses/{e['id']}/void", WHY),
        lambda: boss.post(f"/customer-refunds/{r['id']}/approve", {}),
        lambda: api.get("/bank-position", params={"account_id": account}),
        lambda: api.get("/bank-lines", params={"account_id": account}),
    ):
        assert call().status_code == 404
    assert other.settle(1, expense_id=e["id"], status=404)["code"] == "expense_not_found"
    assert other.refund(p, 1, status=404)
    assert other.entries(source_id=e["id"]) == []


def test_the_bill_of_an_expense(b):
    """People see their own, approvers see all, and after the decision it stays."""
    from tests.integration.test_documents import jpeg, upload

    mine = b.world.api(b.world.member("sales_representative"))
    colleague = b.world.api(b.world.member("sales_representative"))
    account = b.codes()["6000"]
    body = {
        "account_id": account, "payee": "Matatu", "description": "Way to a customer",
        "expense_on": TODAY.isoformat(), "net": "300", "tax": "0",
    }  # fmt: skip
    e = b.ok(mine.post("/expenses", body, headers=key()), 201)
    doc = upload(b, "expense", e["id"], jpeg(), api=mine)
    content = f"/documents/{doc['id']}/content"
    query = {"owner": "expense", "owner_id": e["id"]}
    assert mine.get(content).status_code == 200 and b.owner.get(content).status_code == 200
    assert colleague.get(content).status_code == 404
    assert colleague.get("/documents", params=query).status_code == 404
    assert colleague.post(f"/documents/{doc['id']}/remove", WHY).status_code == 404
    second = upload(b, "expense", e["id"], jpeg(color=(1, 2, 3)), api=mine)
    b.ok(mine.post(f"/documents/{second['id']}/remove", WHY), 204)
    b.rule("expenses", e)
    r = mine.post(f"/documents/{doc['id']}/remove", WHY)
    assert r.json()["code"] == "document_fixed" and mine.get(content).status_code == 200
    assert Books().owner.get(content).status_code == 404
