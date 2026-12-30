"""Phase 4: requests, orders, approvals, amendments, payments, receipts, shipments and landed cost."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal as D
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.core.db import uow
from tests.integration.helpers import owner_engine
from tests.integration.test_opportunities import Market

TODAY = date.today()
WHY = {"reason": "Testing this step"}


def key():
    return {"Idempotency-Key": str(uuid4())}


class Trade(Market):
    """Procurement prepares, the owner approves, the accountant pays and approves costs, the warehouse receives."""

    def __init__(self):
        super().__init__()
        self.buyer = self.world.api(self.world.member("procurement_officer"))
        self.books = self.world.api(self.world.member("accountant"))
        self.store = self.world.api(self.world.member("warehouse_manager"))
        self.vendor = self.supplier("Zawadi Imports", self.buyer)

    def draft(self, items=None, api=None, status=201, **extra):
        body = {
            "supplier_id": self.vendor["id"], "currency": "KES", "incoterm": "FOB", "named_place": "Mombasa",
            "items": items or [self.line()], **extra,
        }  # fmt: skip
        return self.ok((api or self.buyer).post("/purchase-orders", body), status)

    def line(self, variant=None, quantity="100", price="50", **extra):
        return {
            "variant_id": (variant or self.variant)["id"], "unit_code": "piece", "quantity": quantity,
            "unit_price": price, **extra,
        }  # fmt: skip

    def act(self, order, action, api=None, status=200, **body):
        if action in ("submit", "approve", "return", "amend"):
            body.setdefault("version", self.order(order)["version"])
        return self.ok((api or self.buyer).post(f"/purchase-orders/{order['id']}/{action}", body), status)

    def order(self, order, api=None):
        return self.ok((api or self.buyer).get(f"/purchase-orders/{order['id']}"))

    def approved(self, **kw):
        order = self.draft(**kw)
        self.act(order, "submit")
        return self.act(order, "approve", self.owner)

    def pay(self, order, amount, kind="deposit", status=201, headers=None, **extra):
        body = {"kind": kind, "amount": amount, "paid_on": TODAY.isoformat(), "reference": "TT-1", **extra}
        r = self.books.post(f"/purchase-orders/{order['id']}/payments", body, headers=headers or key())
        return self.ok(r, status)

    def receive(self, order, received, rejected="0", api=None, status=201, line=0, headers=None, **extra):
        item = {"order_item_id": order["items"][line]["id"], "received": received, "rejected": rejected}
        if rejected != "0":
            item["rejection_reason"] = "Water damage"
        body = {"order_id": order["id"], "received_on": TODAY.isoformat(), "items": [item], **extra}
        return self.ok((api or self.store).post("/receipts", body, headers=headers or key()), status)

    def shipment(self, lines, **extra):
        s = self.ok(self.buyer.post("/shipments", {"mode": "sea", **extra}), 201)
        return self.put_goods(s, lines)

    def put_goods(self, s, lines, status=200):
        items = [
            {"order_item_id": o["items"][0]["id"], "quantity": q, **(size or {})} for o, q, size in lines
        ]
        version = self.ok(self.buyer.get(f"/shipments/{s['id']}"))["version"]
        return self.ok(
            self.buyer.put(f"/shipments/{s['id']}/items", {"version": version, "items": items}), status
        )

    def event(self, s, kind, days_ago=0, status=200):
        body = {"kind": kind, "occurred_on": (TODAY - timedelta(days=days_ago)).isoformat()}
        return self.ok(self.buyer.post(f"/shipments/{s['id']}/events", body), status)

    def arrive(self, s):
        for kind, ago in (
            ("departed", 9),
            ("arrived", 3),
            ("customs_entry", 2),
            ("customs_released", 1),
            ("delivered", 0),
        ):
            s = self.event(s, kind, ago)
        return s

    def cost(self, s, kind, amount, status=201, api=None, **extra):
        body = {
            "kind": kind, "description": f"Some {kind}", "stage": "actual", "amount": amount, "currency": "KES",
            "incurred_on": TODAY.isoformat(), "evidence": "INV-1", **extra,
        }  # fmt: skip
        return self.ok((api or self.buyer).post(f"/shipments/{s['id']}/costs", body, headers=key()), status)

    def costing(self, s, treatment="absorb"):
        return self.ok(self.buyer.get(f"/shipments/{s['id']}/costing", params={"loss_treatment": treatment}))

    def submit(self, s, status=201, api=None, treatment="absorb", **extra):
        body = {"loss_treatment": treatment, "total": self.costing(s, treatment)["total"], **extra}
        return self.ok((api or self.buyer).post(f"/shipments/{s['id']}/costing/submit", body), status)


@pytest.fixture
def t():
    return Trade()


# --- Requests ---


def test_request_to_order(t):
    sales = t.world.api(t.world.member("sales_representative"))
    body = {"reason": "Running low", "items": [{"variant_id": t.variant["id"], "quantity": "500"}]}
    r = t.ok(sales.post("/requisitions", body), 201)
    assert r["number"] == f"REQ-{TODAY.year}-0001" and r["is_mine"]
    assert sales.post(f"/requisitions/{r['id']}/approve").status_code == 403
    own = t.ok(t.buyer.post("/requisitions", body), 201)
    assert t.buyer.post(f"/requisitions/{own['id']}/approve").json()["code"] == "self_approval"
    assert {x["id"] for x in t.ok(sales.get("/requisitions"))["items"]} == {r["id"]}
    assert t.draft(requisition_id=r["id"], status=409)["code"] == "invalid_transition"
    t.ok(t.buyer.post(f"/requisitions/{r['id']}/approve"))
    order = t.draft(requisition_id=r["id"])
    assert order["requisition_number"] == r["number"]
    assert t.draft(requisition_id=r["id"], status=409)["code"] == "invalid_transition"
    t.act(order, "cancel", **WHY)
    assert t.ok(sales.get("/requisitions"))["items"][0]["status"] == "approved"


# --- Orders ---


def test_order_from_draft_to_closed(t):
    order = t.draft(discount="500", deposit_percent="30")
    assert (order["number"], order["status"], D(order["total"]), D(order["deposit_due"])) == (
        f"PO-{TODAY.year}-0001", "draft", D(4500), D(1350),
    )  # fmt: skip
    assert t.receive(order, "1", status=409)["code"] == "invalid_transition"
    assert t.pay(order, "1", status=409)["code"] == "invalid_transition"
    t.act(order, "submit")
    order = t.act(order, "approve", t.owner)
    confirmed = {"confirmed_on": TODAY.isoformat(), "supplier_reference": "PI-77"}
    assert t.act(order, "confirm", **confirmed)["status"] == "confirmed"
    t.receive(order, "60", rejected="10")
    o = t.order(order)
    item = o["items"][0]
    assert o["status"] == "partially_received"
    assert [D(item[k]) for k in ("accepted_units", "rejected_units", "outstanding_units")] == [
        D(50),
        D(10),
        D(50),
    ]
    assert t.act(order, "close", status=422)["code"] == "reason_required"
    t.receive(order, "50")
    assert t.order(order)["status"] == "received"
    assert t.act(order, "close")["status"] == "closed"
    assert t.receive(order, "1", status=409)["code"] == "invalid_transition"
    kinds = [e["kind"] for e in t.order(order)["events"]]
    assert kinds == ["created", "submitted", "approved", "confirmed", "closed"]


def test_nobody_approves_what_they_prepared(t):
    second = t.world.api(t.world.member("tenant_administrator"))
    mine = t.draft(api=t.owner)
    t.act(mine, "submit", t.owner)
    assert t.act(mine, "approve", t.owner, 403)["code"] == "self_approval"
    # Neither may somebody whose change another person submitted.
    order = t.draft()
    body = {k: order[k] for k in ("currency", "incoterm", "named_place", "version")}
    t.ok(
        t.owner.put(
            f"/purchase-orders/{order['id']}",
            {**body, "items": [t.line(id=order["items"][0]["id"], price="99")]},
        )
    )
    t.act(order, "submit")
    assert t.act(order, "approve", t.owner, 403)["code"] == "self_approval"
    assert not t.order(order, t.owner)["can_approve"] and t.order(order, second)["can_approve"]
    assert t.act(order, "approve", second)["status"] == "approved"
    assert t.buyer.post(f"/purchase-orders/{order['id']}/approve", {"version": 1}).status_code == 403


def test_approval_is_for_the_version_that_was_seen(t):
    order = t.draft()
    t.act(order, "submit")
    seen = t.order(order)["version"]
    t.act(order, "return", **WHY)
    body = {k: order[k] for k in ("currency", "incoterm", "named_place", "version")}
    t.ok(t.buyer.put(f"/purchase-orders/{order['id']}", {**body, "items": [t.line(price="9999")]}))
    t.act(order, "submit")
    assert t.act(order, "approve", t.owner, 409, version=seen)["code"] == "stale_version"


def test_amendment_needs_a_new_approval_and_keeps_the_old_order(t):
    order = t.approved()
    t.pay(order, "1000")
    t.receive(order, "40")
    a = t.act(order, "amend", **WHY)
    assert (a["status"], a["revision"]) == ("draft", 2)
    assert t.receive(order, "1", status=409)["code"] == "invalid_transition"
    body = {k: a[k] for k in ("currency", "incoterm", "named_place", "version")}
    url, line = f"/purchase-orders/{order['id']}", a["items"][0]["id"]
    assert (
        t.buyer.put(url, {**body, "items": [t.line(id=line, quantity="39")]}).json()["code"]
        == "below_shipped"
    )
    assert t.buyer.put(url, {**body, "items": [t.line()]}).json()["code"] == "line_in_use"
    assert (
        t.buyer.put(url, {**body, "currency": "USD", "items": [t.line(id=line)]}).json()["code"]
        == "currency_in_use"
    )
    t.ok(t.buyer.put(url, {**body, "items": [t.line(id=line, quantity="40", price="60")]}))
    t.act(order, "submit")
    done = t.act(order, "approve", t.owner)
    # Everything of the smaller order has arrived already.
    assert (done["status"], D(done["total"]), D(done["balance"])) == ("received", D(2400), D(1400))
    old = t.ok(t.books.get(f"{url}/revisions/1"))
    assert (D(old["items"][0]["quantity"]), D(old["items"][0]["unit_price"])) == (D(100), D(50))
    with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=t.world.tenant_id) as db:
        db.execute(text("UPDATE purchase_order_events SET note = 'x'"))


def test_numbers_have_no_gaps_even_when_requests_fail_or_race(t):
    t.draft(supplier_id=str(uuid4()), status=404)
    bad = [{**t.line(), "variant_id": str(uuid4())}]
    t.draft(bad, status=404)
    me = t.buyer
    body = {"supplier_id": t.vendor["id"], "currency": "KES", "incoterm": "LOCAL", "items": [t.line()]}
    with ThreadPoolExecutor(6) as pool:
        got = [r.json()["number"] for r in pool.map(lambda _: me.post("/purchase-orders", body), range(6))]
    assert sorted(got) == [f"PO-{TODAY.year}-{n:04d}" for n in range(1, 7)]


@pytest.mark.parametrize(
    "bad",
    [
        {"items": []}, {"named_place": ""}, {"discount": "99999"}, {"deposit_percent": "101"}, {"currency": "kes"},
        {"incoterm": "XXX"},
    ],
)  # fmt: skip
def test_bad_orders(t, bad):
    body = {
        "supplier_id": t.vendor["id"],
        "currency": "KES",
        "incoterm": "FOB",
        "named_place": "X",
        "items": [t.line()],
    }
    assert t.buyer.post("/purchase-orders", {**body, **bad}).status_code == 422
    twice = [t.line(), t.line()]
    assert t.buyer.post("/purchase-orders", {**body, "items": twice}).status_code == 422
    assert t.buyer.post("/purchase-orders", {**body, "items": [t.line(quantity="-1")]}).status_code == 422


def test_cancel_only_when_nothing_is_bound(t):
    order = t.approved()
    p = t.pay(order, "100")
    assert t.act(order, "cancel", status=409, **WHY)["code"] == "payment_outstanding"
    t.pay(order, "100", kind="refund")
    s = t.shipment([(order, "10", None)])
    assert t.act(order, "cancel", status=409, **WHY)["code"] == "shipment_open"
    t.ok(t.buyer.post(f"/shipments/{s['id']}/cancel", WHY))
    assert t.act(order, "cancel", **WHY)["status"] == "cancelled"
    assert t.books.post(f"/purchase-orders/{order['id']}/payments/{p['id']}/reverse", WHY).status_code == 409


# --- Payments ---


def test_payments(t):
    order = t.approved()
    headers = key()
    first = t.pay(order, "2000", headers=headers)
    assert t.pay(order, "2000", headers=headers)["id"] == first["id"]  # Sent twice, recorded once
    assert D(t.order(order)["paid"]) == 2000
    assert t.pay(order, "3000.01", "balance", 409)["code"] == "overpayment"
    assert t.pay(order, "2000.01", "refund", 409)["code"] == "refund_too_high"
    url = f"/purchase-orders/{order['id']}/payments"
    assert t.books.post(url, {"kind": "deposit"}).status_code == 422  # No key
    t.ok(t.books.post(f"{url}/{first['id']}/reverse", WHY), 204)
    assert t.books.post(f"{url}/{first['id']}/reverse", WHY).json()["code"] == "invalid_transition"
    o = t.order(order)
    assert D(o["paid"]) == 0 and [p["kind"] for p in o["payments"]] == ["deposit", "reversal"]
    assert t.buyer.post(url, {}, headers=key()).status_code == 403
    with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=t.world.tenant_id) as db:
        db.execute(text("UPDATE supplier_payments SET amount = 1"))


def test_parallel_payments_cannot_exceed_the_order(t):
    order = t.approved()
    body = {"kind": "balance", "amount": "3000", "paid_on": TODAY.isoformat(), "reference": "X"}
    with ThreadPoolExecutor(5) as pool:
        codes = sorted(
            r.status_code
            for r in pool.map(
                lambda _: t.books.post(f"/purchase-orders/{order['id']}/payments", body, headers=key()),
                range(5),
            )
        )
    assert codes == [201, 409, 409, 409, 409]


def test_payment_in_foreign_currency_keeps_its_rate(t):
    order = t.approved(currency="USD")
    assert t.pay(order, "100", status=422)["code"] == "exchange_rate_required"
    assert D(t.pay(order, "100", exchange_rate="129.5")["base_amount"]) == D(12950)
    rate = {"currency": "USD", "rate": "140", "effective_on": TODAY.isoformat(), "source": "test"}
    t.ok(t.owner.post("/exchange-rates", rate), 201)
    assert D(t.pay(order, "100")["exchange_rate"]) == 140
    assert D(t.order(order)["payments"][0]["exchange_rate"]) == D("129.5")


# --- Receipts ---


def test_over_receipt_needs_right_and_reason(t):
    order = t.approved()
    attendant = t.world.api(t.world.member("warehouse_attendant"))
    t.receive(order, "90", api=attendant)
    assert t.receive(order, "11", status=409)["code"] == "over_receipt"
    extra = {"over_receipt_reason": "Supplier sent a spare"}
    assert t.receive(order, "11", api=attendant, status=403, **extra)["code"] == "permission_denied"
    t.receive(order, "11", rejected="1")  # The extra one refused: nothing over
    assert t.receive(order, "1", **extra)["over_receipt_reason"]
    assert D(t.order(order)["items"][0]["accepted_units"]) == 101


def test_parallel_receipts_cannot_exceed_the_order(t):
    order = t.approved()
    item = {"order_item_id": order["items"][0]["id"], "received": "60"}
    body = {"order_id": order["id"], "received_on": TODAY.isoformat(), "items": [item]}
    with ThreadPoolExecutor(5) as pool:
        codes = sorted(
            r.status_code
            for r in pool.map(lambda _: t.store.post("/receipts", body, headers=key()), range(5))
        )
    assert codes == [201, 409, 409, 409, 409]
    headers = key()
    body["items"][0]["received"] = "40"
    with ThreadPoolExecutor(4) as pool:
        ids = {
            r.json()["id"]
            for r in pool.map(lambda _: t.store.post("/receipts", body, headers=headers), range(4))
        }
    assert len(ids) == 1 and D(t.order(order)["items"][0]["accepted_units"]) == 100


def test_void_a_receipt(t):
    order = t.approved()
    r = t.receive(order, "100")
    assert t.order(order)["status"] == "received"
    t.ok(t.store.post(f"/receipts/{r['id']}/void", WHY))
    assert t.order(order)["status"] == "approved"
    assert t.store.post(f"/receipts/{r['id']}/void", WHY).json()["code"] == "invalid_transition"
    with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=t.world.tenant_id) as db:
        db.execute(text("UPDATE goods_receipt_items SET received = 1"))


def test_who_receives_sees_no_prices(t):
    draft, order = t.draft(), t.approved(notes="Agreed 7777 each", payment_terms="Net 7777")
    t.pay(order, "77")
    seen = t.ok(t.store.get(f"/purchase-orders/{order['id']}"))
    assert seen["total"] is None and seen["payments"] is None and seen["items"][0]["unit_price"] is None
    assert "7777" not in str(seen) and "50.0" not in str(seen)
    assert [o["id"] for o in t.ok(t.store.get("/purchase-orders"))["items"]] == [order["id"]]
    assert t.store.get(f"/purchase-orders/{draft['id']}").status_code == 404
    s = t.shipment([(order, "10", None)])
    assert t.store.get(f"/shipments/{s['id']}").status_code == 200
    for path in ("costs", "costing", "charge-estimate"):
        assert t.store.get(f"/shipments/{s['id']}/{path}").status_code == 403
    assert t.store.get("/landed-costs").status_code == 403
    for api in (t.marketer, t.supervisor):
        for path in (
            "/purchase-orders",
            "/shipments",
            "/receipts",
            "/landed-costs",
            "/charge-rates",
            "/requisitions",
        ):
            assert api.get(path).status_code == 403
    d = t.ok(t.store.get("/dashboard"))
    assert d["supply"]["orders_open"] is None and d["supply"]["totals"] == []


# --- Shipments ---


def test_shipment_across_orders_and_partial_shipments(t):
    one, two = t.approved(), t.approved()
    s = t.shipment([(one, "60", None), (two, "100", None)])
    assert s["orders"] == [one["number"], two["number"]]
    second = t.ok(t.buyer.post("/shipments", {"mode": "air"}), 201)
    assert t.put_goods(second, [(one, "41", None)], 409)["code"] == "more_than_ordered"
    t.put_goods(second, [(one, "40", None)])
    s = t.arrive(s)
    assert (s["status"], s["customs_status"]) == ("delivered", "released")
    t.receive(one, "50", rejected="5", shipment_id=s["id"])
    s = t.ok(t.buyer.get(f"/shipments/{s['id']}"))
    item = next(i for i in s["items"] if i["order_id"] == one["id"])
    assert (D(item["received"]), D(item["rejected"]), D(item["short"])) == (D(50), D(5), D(15))
    # What did not arrive in good condition can be sent again: 100 - 45 accepted - 40 on the way.
    third = t.ok(t.buyer.post("/shipments", {"mode": "air"}), 201)
    assert t.put_goods(third, [(one, "15.5", None)], 409)["open"].startswith("15.0")
    t.put_goods(third, [(one, "15", None)])
    assert t.receive(two, "1", shipment_id=second["id"], status=409)["code"] == "invalid_transition"
    t.event(second, "departed")
    assert t.receive(two, "1", shipment_id=second["id"], status=422)["code"] == "not_in_shipment"


def test_parallel_shipments_cannot_send_more_than_ordered(t):
    order = t.approved()
    ships = [t.ok(t.buyer.post("/shipments", {"mode": "sea"}), 201) for _ in range(4)]
    items = [{"order_item_id": order["items"][0]["id"], "quantity": "60"}]
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(
            r.status_code
            for r in pool.map(
                lambda s: t.buyer.put(f"/shipments/{s['id']}/items", {"version": 1, "items": items}), ships
            )
        )
    assert codes == [200, 409, 409, 409]


def test_milestones(t):
    s = t.ok(t.buyer.post("/shipments", {"mode": "sea", "expected_arrival": "2020-01-02"}), 201)
    assert t.event(s, "departed", status=409)["code"] == "shipment_empty"
    t.put_goods(s, [(t.approved(), "10", None)])
    t.event(s, "departed", 5)
    assert t.event(s, "arrived", 6, 422)["code"] == "dates_out_of_order"
    assert t.event(s, "arrived", -1, 422)["code"] == "future_date"
    assert t.ok(t.buyer.get("/shipments"))["items"][0]["is_late"]
    s = t.event(s, "arrived", 2)
    assert s["status"] == "arrived" and not s["is_late"]
    wrong = next(e for e in s["events"] if e["kind"] == "arrived")
    s = t.ok(t.buyer.post(f"/shipments/{s['id']}/events/{wrong['id']}/void", WHY))
    assert (s["status"], s["arrived_on"]) == ("in_transit", None)
    assert len(s["events"]) == 2  # Still in the history


# --- Costs ---


def test_costs_already_in_the_price_are_pointed_out(t):
    cif, fob = t.approved(incoterm="CIF"), t.approved(incoterm="FOB")
    s = t.shipment([(cif, "100", None), (fob, "100", None)])
    r = t.cost(s, "freight", "1000", 409)
    assert (r["code"], r["orders"]) == ("included_in_price", [cif["id"]])
    t.cost(s, "freight", "1000", order_id=fob["id"])
    t.cost(s, "freight", "50", outside_terms_note="Surcharge billed by the line")
    c = t.costing(s)
    by_order = {line["order_number"]: D(line["charges"]) for line in c["lines"]}
    assert by_order == {cif["number"]: D(25), fob["number"]: D(1025)}


def test_estimates_are_settled_by_real_costs(t):
    s = t.shipment([(t.approved(), "100", None)])
    e = t.cost(s, "freight", "900", stage="estimate", evidence="")
    assert D(t.costing(s)["charges"]) == 900
    assert t.cost(s, "freight", "1", 422, evidence="")["code"] == "validation_failed"
    assert t.cost(s, "duty", "1", 422, replaces_id=e["id"])["code"] == "wrong_estimate"
    a = t.cost(s, "freight", "1100", replaces_id=e["id"])
    c = t.costing(s)
    assert D(c["charges"]) == 1100
    assert [D(c["reconciliation"][0][k]) for k in ("estimated", "actual", "difference")] == [
        D(900),
        D(1100),
        D(200),
    ]
    t.ok(t.buyer.post(f"/shipments/{s['id']}/costs/{a['id']}/void", WHY), 204)
    assert D(t.costing(s)["charges"]) == 900  # The estimate counts again
    with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=t.world.tenant_id) as db:
        db.execute(text("UPDATE cost_components SET amount = 1"))


def test_landed_cost_end_to_end_by_hand(t):
    rate = {
        "currency": "USD",
        "rate": "130",
        "effective_on": (TODAY - timedelta(days=30)).isoformat(),
        "source": "test",
    }
    t.ok(t.owner.post("/exchange-rates", rate), 201)
    other = t.make_variant("MF-2")
    # 2 cartons of 200 at 100 USD, 10 % discount on the order: 180 USD x 130 = 23400 for 400 pieces.
    usd = t.approved(
        items=[t.line(unit_code="carton", quantity="2", price="100")], currency="USD", discount="20"
    )
    kes = t.approved(items=[t.line(other, quantity="100", price="66")])
    s = t.shipment([(usd, "400", {"weight_kg": "300"}), (kes, "100", {"weight_kg": "100"})])
    s = t.arrive(s)
    t.cost(s, "freight", "4000", allocation="weight")
    t.cost(s, "duty", "30", currency="USD", exchange_rate="100")
    t.cost(s, "vat", "5000", recoverable=True)
    assert set(t.costing(s)["blockers"]) == {"not_received"}
    assert t.submit(s, 409)["blockers"] == ["not_received"]
    t.receive(usd, "400", rejected="8", shipment_id=s["id"])
    t.receive(kes, "100", shipment_id=s["id"])
    c = t.costing(s)
    assert c["blockers"] == [] and c["needs_loss_note"]
    a, b = c["lines"]
    # Freight by weight 3000 and 1000. Duty 3000 by value 23400 : 6600 is 2340 and 660.
    assert (D(a["goods"]), D(a["charges"]), D(b["goods"]), D(b["charges"])) == (
        D(23400),
        D(5340),
        D(6600),
        D(1660),
    )
    # 28740 / 392 and 8260 / 100
    assert (D(a["unit_cost"]), D(b["unit_cost"])) == (D("73.316327"), D("82.6"))
    assert [D(c[k]) for k in ("total", "recoverable", "cash_needed")] == [D(37000), D(5000), D(42000)]

    assert t.submit(s, 422)["code"] == "loss_note_required"
    wrong = {"loss_treatment": "absorb", "total": "1", "note": "Some water damage"}
    assert t.buyer.post(f"/shipments/{s['id']}/costing/submit", wrong).json()["code"] == "figures_changed"
    landed = t.submit(s, note="Some water damage")
    # Nothing underneath can move while it waits, or afterwards.
    assert t.cost(s, "other", "1", 409)["code"] == "landed_cost_exists"
    assert t.receive(usd, "1", shipment_id=s["id"], status=409)["code"] == "landed_cost_exists"
    assert t.act(usd, "amend", status=409, **WHY)["code"] == "landed_cost_exists"
    url = f"/landed-costs/{landed['id']}"
    assert t.buyer.post(f"{url}/approve").status_code == 403
    done = t.ok(t.books.post(f"{url}/approve"))
    assert done["status"] == "approved" and D(done["costing"]["lines"][0]["unit_cost"]) == D("73.316327")
    assert t.ok(t.buyer.get(f"/shipments/{s['id']}"))["status"] == "closed"
    with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=t.world.tenant_id) as db:
        db.execute(text("UPDATE landed_cost_lines SET unit_cost = 1"))

    # A late invoice: reopen, add, approve an adjustment. The old version stays.
    t.ok(t.books.post(f"/shipments/{s['id']}/costing/reopen", WHY))
    t.cost(s, "clearance", "392", order_id=usd["id"])
    c = t.costing(s)
    assert D(c["lines"][0]["previous_unit_cost"]) == D("73.316327")
    second = t.submit(s, note="Late clearance invoice")
    assert second["version"] == 2
    t.ok(t.books.post(f"/landed-costs/{second['id']}/approve"))
    rows = t.ok(t.books.get("/landed-costs", params={"shipment_id": s["id"]}))["items"]
    assert [(r["version"], r["status"]) for r in rows] == [(2, "approved"), (1, "superseded")]
    assert D(t.ok(t.books.get(url))["costing"]["total"]) == 37000


def test_nobody_approves_their_own_landed_cost(t):
    order = t.approved(incoterm="LOCAL", named_place="")
    s = t.arrive(t.shipment([(order, "100", None)]))
    t.receive(order, "100", shipment_id=s["id"])
    landed = t.submit(s, api=t.owner)
    assert t.owner.post(f"/landed-costs/{landed['id']}/approve").json()["code"] == "self_approval"
    t.ok(t.books.post(f"/landed-costs/{landed['id']}/reject", WHY))
    t.cost(s, "other", "10")  # Open again
    assert t.submit(s)["version"] == 2


def test_weights_missing_and_rate_missing(t):
    order = t.approved(currency="EUR")
    s = t.arrive(t.shipment([(order, "100", None)]))
    refused(t.buyer.get(f"/shipments/{s['id']}/charge-estimate"), "exchange_rate_missing")
    t.cost(s, "freight", "10", allocation="weight")
    assert {"exchange_rate_missing", "cannot_allocate"} <= set(t.costing(s)["blockers"])
    body = {"version": 2, "rates": {"EUR": "150"}, "note": "As the bank charged"}
    c = t.ok(t.buyer.put(f"/shipments/{s['id']}/goods-rates", body))
    assert D(c["goods"]) == 750_000 and "exchange_rate_missing" not in c["blockers"]


# --- Duty rates ---


def test_charges_are_estimated_from_own_rates_only(t):
    order = t.approved()
    s = t.shipment([(order, "100", None)], expected_arrival=TODAY.isoformat())
    url = f"/shipments/{s['id']}/charge-estimate"
    e = t.ok(t.buyer.get(url))
    assert e["charges"] == [] and e["without_hs_code"] == ["Cloth, MF-1"]  # Nothing ships with the software
    v = t.variant
    body = {k: v[k] for k in ("name", "sku", "attributes", "packs", "version", "base_unit_code")}
    t.ok(t.owner.put(f"/variants/{v['id']}", {**body, "hs_code": "630710"}))
    assert t.ok(t.buyer.get(url))["without_duty_rate"] == ["Cloth, MF-1"]

    def rate(kind, name, percent, basis="customs_value", hs=None, start="2020-01-01", end=None, status=201):
        r = {"hs_code": hs, "kind": kind, "name": name, "percent": percent, "basis": basis,
             "effective_from": start, "effective_to": end, "source": "Fictional test rate"}  # fmt: skip
        return t.ok(t.buyer.post("/charge-rates", r), status)

    rate("duty", "Duty", "10", hs="630710", end="2021-01-01")  # Out of date
    rate("duty", "Duty", "20", hs="630710", start="2021-01-02")
    rate("duty", "Duty", "99", hs="999999")
    gone = rate("levy", "Levy", "50")
    t.ok(t.buyer.post(f"/charge-rates/{gone['id']}/withdraw", WHY))
    refused(t.buyer.post(f"/charge-rates/{gone['id']}/withdraw", WHY), "invalid_transition")
    refused(Trade().buyer.post(f"/charge-rates/{gone['id']}/withdraw", WHY), "rate_not_found", 404)
    rate("levy", "Levy", "2")
    rate("levy", "Levy", "3", status=409)
    rate("vat", "Tax", "10", basis="customs_value_and_charges")
    t.cost(s, "freight", "1000", stage="estimate", evidence="")
    e = t.ok(t.buyer.get(url))
    # Customs value 5000 + 1000. Duty 1200, levy 120, tax 10 % of 7320.
    assert D(e["customs_value"]) == 6000
    assert {c["kind"]: D(c["amount"]) for c in e["charges"]} == {
        "duty": D(1200),
        "levy": D(120),
        "vat": D(732),
    }
    assert t.marketer.post("/charge-rates", {}).status_code == 403


# --- Isolation ---


def test_other_tenants_records_look_missing(t):
    o = Trade()
    order = o.approved()
    s = o.shipment([(order, "100", None)])
    e = o.event(s, "departed", 1)["events"][0]
    c = o.cost(s, "other", "5")
    p = o.pay(order, "5")
    r = o.receive(order, "10")
    req = o.ok(
        o.buyer.post(
            "/requisitions",
            {"reason": "Secret need", "items": [{"variant_id": o.variant["id"], "quantity": "1"}]},
        ),
        201,
    )
    foreign = {"o": order["id"], "i": order["items"][0]["id"], "s": s["id"], "e": e["id"], "c": c["id"], "p": p["id"], "r": r["id"], "q": req["id"], "v": o.variant["id"], "u": o.vendor["id"]}  # fmt: skip
    mine, my_ship = t.approved(), t.ok(t.buyer.post("/shipments", {"mode": "sea"}), 201)
    a = t.owner

    def attempts(x):
        base = {"currency": "KES", "incoterm": "LOCAL"}
        pay = {"kind": "deposit", "amount": "1", "paid_on": TODAY.isoformat(), "reference": "x"}
        got = {"order_item_id": x["i"], "received": "1"}
        cost = {"kind": "other", "description": "xx", "stage": "estimate", "amount": "1", "currency": "KES", "incurred_on": TODAY.isoformat()}  # fmt: skip
        return [
            a.get(f"/purchase-orders/{x['o']}"),
            a.put(f"/purchase-orders/{x['o']}", {**base, "version": 1, "items": [t.line()]}),
            a.post(f"/purchase-orders/{x['o']}/submit", {"version": 1}),
            a.post(f"/purchase-orders/{x['o']}/approve", {"version": 1}),
            a.post(f"/purchase-orders/{x['o']}/amend", {"version": 1, **WHY}),
            a.post(f"/purchase-orders/{x['o']}/cancel", WHY),
            a.post(f"/purchase-orders/{x['o']}/payments", pay, headers=key()),
            a.post(f"/purchase-orders/{x['o']}/payments/{x['p']}/reverse", WHY),
            a.post(f"/purchase-orders/{mine['id']}/payments/{x['p']}/reverse", WHY),
            a.get(f"/purchase-orders/{x['o']}/revisions/1"),
            a.post("/purchase-orders", {**base, "supplier_id": x["u"], "items": [t.line()]}),
            a.post(
                "/purchase-orders",
                {**base, "supplier_id": t.vendor["id"], "items": [{**t.line(), "variant_id": x["v"]}]},
            ),
            a.post(
                "/purchase-orders",
                {**base, "supplier_id": t.vendor["id"], "requisition_id": x["q"], "items": [t.line()]},
            ),
            a.post(f"/requisitions/{x['q']}/approve"),
            a.post(
                "/receipts",
                {"order_id": x["o"], "received_on": TODAY.isoformat(), "items": [got]},
                headers=key(),
            ),
            a.post(
                "/receipts",
                {"order_id": mine["id"], "received_on": TODAY.isoformat(), "items": [got]},
                headers=key(),
            ),
            a.post(f"/receipts/{x['r']}/void", WHY),
            a.get(f"/shipments/{x['s']}"),
            a.put(f"/shipments/{x['s']}/items", {"version": 1, "items": []}),
            a.put(
                f"/shipments/{my_ship['id']}/items",
                {"version": 1, "items": [{"order_item_id": x["i"], "quantity": "1"}]},
            ),
            a.post(f"/shipments/{x['s']}/events", {"kind": "note", "occurred_on": TODAY.isoformat()}),
            a.post(f"/shipments/{x['s']}/events/{x['e']}/void", WHY),
            a.post(f"/shipments/{my_ship['id']}/events/{x['e']}/void", WHY),
            a.post(f"/shipments/{x['s']}/costs", cost, headers=key()),
            a.post(f"/shipments/{my_ship['id']}/costs", {**cost, "order_id": x["o"]}, headers=key()),
            a.post(f"/shipments/{my_ship['id']}/costs/{x['c']}/void", WHY),
            a.get(f"/shipments/{x['s']}/costs"),
            a.get(f"/shipments/{x['s']}/costing"),
            a.get(f"/shipments/{x['s']}/charge-estimate"),
            a.get(f"/suppliers/{x['u']}/contacts"),
        ]

    found, missing = attempts(foreign), attempts({k: str(uuid4()) for k in foreign})
    assert [r.status_code for r in found] == [404] * len(found)
    assert [r.json()["detail"] for r in found] == [r.json()["detail"] for r in missing]
    for path in (
        "/purchase-orders",
        "/requisitions",
        "/receipts",
        "/shipments",
        "/landed-costs",
        "/charge-rates",
        "/samples",
    ):
        body = a.get(path).text
        assert not any(i in body for i in foreign.values()), path


# --- Contacts and retention ---


def test_supplier_contacts_are_kept_apart_and_expire(t):
    from app.domains.privacy.service import apply_retention

    url = f"/suppliers/{t.vendor['id']}/contacts"
    person = {"name": "Li Wei", "email": "li@factory.example"}
    t.ok(t.buyer.put(url, {"contacts": [person]}))
    for bad in ({"name": "Li"}, {"email": "a@b.example"}, {**person, "passport": "X1"}):
        assert t.buyer.put(url, {"contacts": [bad]}).status_code == 422
    assert t.books.get(url).status_code == 403
    assert "Li Wei" not in t.owner.get("/audit-events").text + t.books.get("/suppliers").text
    t.draft()

    def age(table, column="updated_at"):
        with owner_engine().begin() as c:
            c.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
            c.execute(
                text(f"UPDATE {table} SET {column} = now() - interval '3 years' WHERE tenant_id = :t"),
                {"t": str(t.world.tenant_id)},
            )
            c.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))

    age("supplier_contacts")
    with uow("app", tenant_id=t.world.tenant_id) as db:
        assert apply_retention(db, t.world.tenant_id).supplier_contacts == 0  # Still ordering there
    age("purchase_orders")
    with uow("app", tenant_id=t.world.tenant_id) as db:
        assert apply_retention(db, t.world.tenant_id).supplier_contacts == 1


# --- Quality ---


def test_samples_and_checks(t):
    body = {"supplier_id": t.vendor["id"], "variant_id": t.variant["id"], "requested_on": TODAY.isoformat()}
    s = t.ok(t.store.post("/samples", body), 201)
    check = {
        "sample_id": s["id"], "result": "failed", "checked_on": TODAY.isoformat(), "checked_units": 10,
        "defective_units": 3, "measurements": [{"code": "gsm", "value": "262"}], "note": "Lighter than agreed",
    }  # fmt: skip
    assert t.store.post("/inspections", check).json()["code"] == "invalid_transition"
    t.ok(t.store.post(f"/samples/{s['id']}/receive", {"received_on": TODAY.isoformat()}))
    unknown = {**check, "measurements": [{"code": "colour", "value": "red"}]}
    assert t.store.post("/inspections", unknown).json()["code"] == "unknown_attribute"
    i = t.ok(t.store.post("/inspections", check), 201)
    assert (i["measurements"][0]["expected"], i["defect_percent"]) == ("300", "30.0")
    seen = t.ok(t.books.get("/samples"))["items"][0]
    assert seen["status"] == "failed" and len(seen["inspections"]) == 1
    assert t.books.post("/inspections", check).status_code == 403
    r = t.receive(t.approved(), "20")
    goods = {**check, "sample_id": None, "receipt_item_id": r["items"][0]["id"]}
    assert t.store.post("/inspections", {**goods, "checked_units": 21}).json()["code"] == "too_many_checked"
    t.ok(t.store.post("/inspections", goods), 201)
    assert len(t.ok(t.store.get(f"/receipts/{r['id']}/inspections"))) == 1
    assert Trade().store.post("/inspections", goods).status_code == 404


def test_dashboard_shows_orders_and_shipments(t):
    order = t.approved()
    t.pay(order, "1000")
    t.receive(order, "20")
    t.act(t.draft(), "submit")
    t.event(t.shipment([(order, "30", None)]), "departed")
    d = t.ok(t.owner.get("/dashboard"))["supply"]
    assert (d["orders_waiting"], d["orders_open"], d["shipments_moving"]) == (1, 1, 1)
    assert [D(d["totals"][0][k]) for k in ("open_value", "to_pay")] == [D(4000), D(4000)]


# --- Steps that are refused because of the state something is in ---

TOMORROW = (TODAY + timedelta(days=1)).isoformat()


def refused(response, code, status=409):
    assert (response.status_code, response.json()["code"]) == (status, code), response.text


def test_a_decided_request_stays_decided(t):
    sales = t.world.api(t.world.member("sales_representative"))
    other = t.world.api(t.world.member("sales_representative"))
    body = {"reason": "Running low", "items": [{"variant_id": t.variant["id"], "quantity": "5"}]}
    url = f"/requisitions/{t.ok(sales.post('/requisitions', body), 201)['id']}"
    assert other.post(f"{url}/cancel").status_code == 404
    role = t.ok(t.owner.post("/roles", {"name": "Approver", "permissions": ["requisition:approve"]}), 201)
    approver = t.world.api(t.world.member(UUID(role["id"])))
    assert approver.post(f"{url}/cancel").status_code == 403
    refused(t.buyer.post(f"{url}/reject", {"reason": "no"}), "validation_failed", 422)
    t.ok(t.buyer.post(f"{url}/reject", WHY))
    refused(t.buyer.post(f"{url}/approve"), "invalid_transition")
    refused(t.buyer.post(f"{url}/reject", WHY), "invalid_transition")
    refused(sales.post(f"{url}/cancel"), "invalid_transition")


def test_order_steps_out_of_turn(t):
    confirm = {"confirmed_on": TODAY.isoformat(), "supplier_reference": "PI-1"}
    order = t.draft()
    for action, body in (
        ("approve", {}),
        ("return", WHY),
        ("amend", WHY),
        ("confirm", confirm),
        ("close", WHY),
    ):
        api = t.owner if action == "approve" else t.buyer
        assert t.act(order, action, api, 409, **body)["code"] == "invalid_transition", action
    t.act(order, "submit")
    put = {k: order[k] for k in ("currency", "incoterm", "named_place")}
    put |= {"version": t.order(order)["version"], "items": [t.line(id=order["items"][0]["id"], price="1")]}
    refused(t.buyer.put(f"/purchase-orders/{order['id']}", put), "invalid_transition")
    assert t.act(order, "submit", status=409)["code"] == "invalid_transition"
    t.act(order, "approve", t.owner)
    assert (
        t.act(order, "confirm", status=422, **{**confirm, "confirmed_on": TOMORROW})["code"] == "future_date"
    )
    assert t.pay(order, "1", status=422, paid_on=TOMORROW)["code"] == "future_date"
    assert t.receive(order, "1", status=422, received_on=TOMORROW)["code"] == "future_date"
    receipt = t.receive(order, "100")
    assert t.act(order, "cancel", status=409, **WHY)["code"] == "invalid_transition"
    t.act(order, "close")
    for action, body in (("amend", WHY), ("confirm", confirm), ("close", WHY), ("cancel", WHY)):
        assert t.act(order, action, status=409, **body)["code"] == "invalid_transition", action
    refused(t.store.post(f"/receipts/{receipt['id']}/void", WHY), "invalid_transition")


def test_order_lines_keep_their_product_and_unit(t):
    order = t.approved()
    t.receive(order, "10")
    a = t.act(order, "amend", **WHY)
    assert t.act(order, "cancel", status=409, **WHY)["code"] == "goods_received"
    url, line = f"/purchase-orders/{order['id']}", a["items"][0]["id"]
    body = {k: a[k] for k in ("currency", "incoterm", "named_place", "version")}
    second = t.make_variant("OTHER-1")
    refused(t.buyer.put(url, {**body, "items": [t.line(second, id=line)]}), "line_product_fixed")
    refused(t.buyer.put(url, {**body, "items": [t.line(id=str(uuid4()))]}), "order_line_not_found", 404)
    assert t.draft([{**t.line(), "unit_code": "nonsense"}], status=422)["code"] == "unknown_unit"
    assert t.draft([{**t.line(), "unit_code": "bale"}], status=422)["code"] == "pack_size_required"
    assert t.draft([t.line(quote_id=str(uuid4()))], status=404)["code"] == "quote_not_found"
    gone = t.supplier("Closed Trading", t.buyer)
    archive = {"name": gone["name"], "is_active": False, "version": gone["version"]}
    t.ok(t.buyer.patch(f"/suppliers/{gone['id']}", archive))
    assert t.draft(supplier_id=gone["id"], status=409)["code"] == "supplier_archived"


def test_receiving_from_an_unknown_shipment(t):
    order, other = t.approved(), Trade()
    foreign = other.shipment([(other.approved(), "1", None)])
    for shipment_id in (foreign["id"], str(uuid4())):
        assert t.receive(order, "1", shipment_id=shipment_id, status=404)["code"] == "shipment_not_found"


def test_shipment_steps_out_of_turn(t):
    order = t.approved()
    dates = {"expected_departure": TOMORROW, "expected_arrival": TODAY.isoformat()}
    s = t.shipment([(order, "100", None)])
    url = f"/shipments/{s['id']}"
    refused(t.buyer.patch(url, {**dates, "version": s["version"]}), "dates_out_of_order", 422)
    refused(t.buyer.patch(url, {"carrier": "X", "version": s["version"] + 5}), "stale_version")
    refused(t.books.post(f"{url}/costing/reopen", WHY), "invalid_transition")
    elsewhere = t.cost(t.shipment([]), "clearance", "10", stage="estimate")
    assert t.cost(s, "clearance", "10", 404, replaces_id=elsewhere["id"])["code"] == "estimate_not_found"
    assert t.cost(s, "clearance", "10", 422, incurred_on=TOMORROW)["code"] == "future_date"
    assert t.cost(s, "clearance", "10", 422, currency="ZAR")["code"] == "exchange_rate_required"
    s = t.arrive(s)
    departed = next(e for e in s["events"] if e["kind"] == "departed")
    delivered = next(e for e in s["events"] if e["kind"] == "delivered")
    t.ok(t.buyer.post(f"{url}/events/{delivered['id']}/void", WHY))
    refused(t.buyer.post(f"{url}/events/{delivered['id']}/void", WHY), "invalid_transition")
    t.receive(order, "100", shipment_id=s["id"])
    refused(t.buyer.post(f"{url}/cancel", WHY), "goods_received")
    assert t.put_goods(s, [(order, "90", None)], 409)["code"] == "goods_received"
    for e in t.ok(t.buyer.get(url))["events"]:
        if e["voided_at"] is None and e["id"] != departed["id"]:
            t.ok(t.buyer.post(f"{url}/events/{e['id']}/void", WHY))
    # Goods that were counted cannot go back to "not left yet".
    refused(t.buyer.post(f"{url}/events/{departed['id']}/void", WHY), "goods_received")

    c = t.cost(s, "clearance", "10")
    t.ok(t.buyer.post(f"{url}/costs/{c['id']}/void", WHY), 204)
    refused(t.buyer.post(f"{url}/costs/{c['id']}/void", WHY), "invalid_transition")
    t.event(s, "delivered")
    landed = t.submit(s)
    refused(t.books.post(f"/landed-costs/{uuid4()}/approve"), "landed_cost_not_found", 404)
    t.ok(t.books.post(f"/landed-costs/{landed['id']}/approve"))
    for step, body in (("approve", None), ("reject", WHY)):
        refused(t.books.post(f"/landed-costs/{landed['id']}/{step}", body), "invalid_transition")
    s = t.ok(t.buyer.get(url))
    assert s["status"] == "closed"
    refused(t.buyer.patch(url, {"carrier": "X", "version": s["version"]}), "invalid_transition")


def test_an_order_on_the_way_cannot_be_closed(t):
    order = t.approved()
    t.receive(order, "40")
    t.shipment([(order, "60", None)])
    assert t.act(order, "close", status=409, **WHY)["code"] == "shipment_open"
