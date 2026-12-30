"""Phase 5: warehouses, batches, the movement ledger, reservations, transfers, counts and stock value."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal as D
from random import Random
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import uow
from app.domains.inventory.service import expire_reservations
from tests.integration.test_purchasing import TODAY, TOMORROW, WHY, Trade, key, refused

YESTERDAY = (TODAY - timedelta(days=1)).isoformat()


class Depot(Trade):
    """`store` runs the warehouse, `keeper` is an attendant, `second` another manager who approves."""

    def __init__(self, method="fifo"):
        super().__init__()
        self.keeper = self.world.api(self.world.member("warehouse_attendant"))
        self.second = self.world.api(self.world.member("warehouse_manager"))
        if method != "fifo":
            tenant = self.ok(self.owner.get("/tenants/current"))
            body = {"stock_costing": method, "version": tenant["version"]}
            self.ok(self.owner.patch("/tenants/current", body))
        self.w = self.warehouse("NBO")

    def warehouse(self, code):
        branch = self.ok(self.owner.post("/branches", {"code": code, "name": f"{code} branch"}), 201)
        body = {"branch_id": branch["id"], "code": code, "name": f"{code} store"}
        return self.ok(self.owner.post("/warehouses", body), 201)

    def bin(self, code="MAIN", warehouse=None):
        return next(b["id"] for b in (warehouse or self.w)["bins"] if b["code"] == code)

    def stock(self, api=None, variant=None):
        return self.ok((api or self.owner).get(f"/stock/{(variant or self.variant)['id']}"))

    def figures(self, variant=None):
        s = self.stock(variant=variant)
        return D(s["on_hand"]), D(s["value"])

    def buy(self, quantity, price, days_ago=0, **extra):
        """A local purchase, so the cost is final at once."""
        order = self.approved(items=[self.line(quantity=str(quantity), price=str(price))], incoterm="LOCAL")
        day = (TODAY - timedelta(days=days_ago)).isoformat()
        return self.receive(order, str(quantity), received_on=day, **extra)

    def adjust(self, kind, items, api=None, status=201, warehouse=None):
        body = {
            "warehouse_id": (warehouse or self.w)["id"],
            "kind": kind,
            "reason": "Testing",
            "items": items,
        }
        return self.ok((api or self.store).post("/stock-adjustments", body, headers=key()), status)

    def approve(self, a, api=None, status=200):
        return self.ok((api or self.second).post(f"/stock-adjustments/{a['id']}/approve"), status)

    def take(self, quantity, batch=0, kind="internal_use", status=200):
        """Goods leave the main bin."""
        place = [p for p in self.stock()["places"] if p["bin_code"] == "MAIN"][batch]
        item = {"batch_id": place["batch_id"], "bin_id": place["bin_id"], "quantity": str(quantity)}
        return self.approve(self.adjust(kind, [item]), status=status)

    def reserve(self, quantity, api=None, status=201, warehouse=None, **extra):
        body = {
            "variant_id": self.variant["id"], "warehouse_id": (warehouse or self.w)["id"], "quantity": str(quantity),
            "note": "For a customer", "expires_on": TOMORROW, **extra,
        }  # fmt: skip
        return self.ok((api or self.store).post("/reservations", body, headers=key()), status)

    def transfer(self, to, quantity, api=None, status=201):
        body = {
            "from_warehouse_id": self.w["id"], "to_warehouse_id": to["id"],
            "lines": [{"variant_id": self.variant["id"], "quantity": str(quantity)}],
        }  # fmt: skip
        return self.ok((api or self.store).post("/transfers", body), status)

    def arrived(self, transfer, parts, api=None, status=200):
        items = [{"item_id": i["id"], "quantity": str(q), "hold": h} for i, q, h in parts]
        url = f"/transfers/{transfer['id']}/receive"
        return self.ok((api or self.keeper).post(url, {"items": items}, headers=key()), status)

    def balanced(self):
        r = self.ok(self.owner.get("/stock/reconciliation"))
        assert r["problems"] == []
        return r

    def ledger(self):
        return self.ok(self.owner.get("/stock/movements", params={"limit": 100}))["items"]


@pytest.fixture
def d():
    return Depot()


# --- Receipts become stock ---


def test_accepted_goods_become_stock_at_cost(d):
    order = d.approved(items=[d.line(quantity="100", price="50")], incoterm="LOCAL", discount="500")
    r = d.receive(order, "60", rejected="10")
    assert r["in_stock"] and r["warehouse_name"] == "NBO store"
    # 50 good pieces at 50 less a tenth
    assert d.figures() == (D(50), D(2250))
    s = d.stock()
    assert (D(s["available"]), D(s["unit_cost"]), s["batches"][0]["number"]) == (50, 45, f"{r['number']}-1")
    (m,) = d.ledger()
    assert (m["kind"], D(m["quantity"]), D(m["value"]), D(m["expense"])) == ("receipt", 50, 2250, 0)
    order = d.approved(incoterm="LOCAL")
    d.receive(order, "5", rejected="5")  # Nothing usable, nothing in stock
    assert d.figures() == (D(50), D(2250))
    d.balanced()


def test_receiving_with_two_warehouses_needs_a_choice(d):
    other = d.warehouse("MSA")
    order = d.approved(incoterm="LOCAL")
    assert d.receive(order, "10", status=422)["code"] == "warehouse_required"
    assert d.receive(order, "10", status=404, warehouse_id=str(uuid4()))["code"] == "warehouse_not_found"
    d.receive(order, "10", warehouse_id=other["id"])
    assert d.stock()["places"][0]["warehouse_name"] == "MSA store"
    version = d.ok(d.owner.patch(f"/warehouses/{d.w['id']}", {"is_active": False, "version": 1}))["version"]
    d.receive(order, "10")  # Only one is left
    assert len(d.stock()["places"]) == 2 and version == 2


def test_receipts_from_before_the_first_warehouse_can_be_booked():
    t = Trade()
    order = t.approved(incoterm="LOCAL")
    r = t.receive(order, "10")
    assert not r["in_stock"]
    void = t.receive(order, "1")
    t.ok(t.store.post(f"/receipts/{void['id']}/void", WHY))
    branch = t.ok(t.owner.post("/branches", {"code": "NBO", "name": "Nairobi"}), 201)
    w = t.ok(t.owner.post("/warehouses", {"branch_id": branch["id"], "code": "NBO", "name": "Store"}), 201)
    waiting = t.ok(t.store.get("/stock/unbooked-receipts"))
    assert [x["number"] for x in waiting] == [r["number"]]
    body = {"warehouse_id": w["id"], "hold": True}
    t.ok(t.store.post(f"/receipts/{r['id']}/book", body), 204)
    refused(t.store.post(f"/receipts/{r['id']}/book", body), "invalid_transition")
    refused(t.store.post(f"/receipts/{void['id']}/book", body), "invalid_transition")
    refused(t.store.post(f"/receipts/{uuid4()}/book", body), "receipt_not_found", 404)
    s = t.ok(t.owner.get(f"/stock/{t.variant['id']}"))
    assert (D(s["on_hand"]), D(s["blocked"]), D(s["available"]), D(s["value"])) == (10, 10, 0, 500)


def test_voiding_a_receipt_takes_the_goods_out(d):
    r = d.buy(100, 10)
    d.reserve(5)
    refused(d.store.post(f"/receipts/{r['id']}/void", WHY), "stock_reserved")
    d.ok(d.store.post(f"/reservations/{d.ok(d.store.get('/reservations'))['items'][0]['id']}/release", WHY))
    d.ok(d.store.post(f"/receipts/{r['id']}/void", WHY))
    assert d.figures() == (0, 0)
    r = d.buy(100, 10)
    d.take(1)
    refused(d.store.post(f"/receipts/{r['id']}/void", WHY), "stock_used")
    d.balanced()


def test_a_receipt_cannot_be_voided_when_its_cost_is_used_up():
    # Both methods can use the cost of a batch that is physically untouched.
    for method in ("fifo", "weighted_average"):
        d = Depot(method)
        first = d.buy(100, 10, days_ago=2)
        d.buy(100, 30, days_ago=1)
        d.take(100, batch=1)  # The newer goods left, the older cost went with them under FIFO
        r = d.store.post(f"/receipts/{first['id']}/void", WHY)
        if method == "fifo":
            refused(r, "stock_used")
        else:  # 100 left at 20 on average; taking out 100 at 10 would leave value without goods
            refused(r, "stock_used")
        d.balanced()


# --- Value ---


def test_fifo_by_hand(d):
    d.buy(100, 20, days_ago=2)
    d.buy(100, 26, days_ago=1)
    d.take(150, status=409)  # Not that many in one batch
    d.take(100)
    d.take(50)
    assert d.figures() == (D(50), D(1300))
    assert [D(m["expense"]) for m in d.ledger()][:2] == [1300, 2000]
    d.balanced()


def test_weighted_average_by_hand():
    d = Depot("weighted_average")
    d.buy(100, 20, days_ago=2)
    d.buy(100, 26, days_ago=1)
    d.take(100)
    d.take(50)
    assert d.figures() == (D(50), D(1150))
    d.balanced()


def test_method_is_fixed_once_there_is_stock(d):
    tenant = d.ok(d.owner.get("/tenants/current"))
    body = {"stock_costing": "weighted_average", "version": tenant["version"]}
    changed = d.ok(d.owner.patch("/tenants/current", body))
    changed = d.ok(
        d.owner.patch("/tenants/current", {"stock_costing": "fifo", "version": changed["version"]})
    )
    d.buy(1, 1)
    body["version"] = changed["version"]
    refused(d.owner.patch("/tenants/current", body), "stock_costing_in_use")
    d.ok(d.owner.patch("/tenants/current", {**body, "stock_costing": "fifo", "name": "Renamed Ltd"}))


@pytest.mark.parametrize(
    ("method", "stock_after", "expense"),
    # 100 at 50 arrive, 40 are used, then 1,000 of freight turn out to belong to them.
    [("fifo", D(3600), D(400)), ("weighted_average", D(3600), D(400))],
)
def test_landed_cost_reaches_stock_and_goods_that_are_gone(method, stock_after, expense):
    d = Depot(method)
    order = d.approved()
    s = d.arrive(d.shipment([(order, "100", None)]))
    d.receive(order, "100", shipment_id=s["id"])
    assert d.stock()["batches"][0]["cost_status"] == "provisional"
    assert d.figures() == (100, 5000)
    d.take(40)
    d.cost(s, "freight", "1000")
    landed = d.submit(s)
    d.ok(d.books.post(f"/landed-costs/{landed['id']}/approve"))
    assert d.stock()["batches"][0]["cost_status"] == "final"
    assert d.figures() == (60, stock_after)
    m = d.ledger()[0]
    assert (m["kind"], D(m["value"]), D(m["expense"])) == ("revaluation", 600, expense)
    # An adjustment later corrects it again, now with fewer goods left.
    d.take(30)
    d.ok(d.books.post(f"/shipments/{s['id']}/costing/reopen", WHY))
    d.cost(s, "clearance", "500")
    landed = d.submit(s)
    d.ok(d.books.post(f"/landed-costs/{landed['id']}/approve"))
    assert d.figures() == (30, D(1800) + D(150))
    total = sum(D(m["value"]) + D(m["expense"]) for m in d.ledger())
    assert total == 6500  # All that was paid is either in stock or gone
    d.balanced()


def test_landed_cost_is_divided_among_several_receipts(d):
    order = d.approved()
    s = d.arrive(d.shipment([(order, "100", None)]))
    d.receive(order, "33", shipment_id=s["id"])
    d.receive(order, "67", shipment_id=s["id"])
    d.cost(s, "freight", "0.01")
    landed = d.submit(s)
    d.ok(d.books.post(f"/landed-costs/{landed['id']}/approve"))
    values = [D(b["value_in"]) for b in d.stock()["batches"]]
    assert sum(values) == D("5000.01") and values[0] in (D(1650), D("1650.01"))
    d.balanced()


def test_booking_after_the_landed_cost_uses_it():
    t = Trade()
    order = t.approved()
    s = t.arrive(t.shipment([(order, "100", None)]))
    r = t.receive(order, "100", shipment_id=s["id"])
    t.cost(s, "freight", "1000")
    landed = t.submit(s)
    t.ok(t.books.post(f"/landed-costs/{landed['id']}/approve"))
    branch = t.ok(t.owner.post("/branches", {"code": "NBO", "name": "Nairobi"}), 201)
    w = t.ok(t.owner.post("/warehouses", {"branch_id": branch["id"], "code": "NBO", "name": "Store"}), 201)
    t.ok(t.store.post(f"/receipts/{r['id']}/book", {"warehouse_id": w["id"]}), 204)
    b = t.ok(t.owner.get(f"/stock/{t.variant['id']}"))["batches"][0]
    assert (D(b["value_in"]), b["cost_status"]) == (6000, "final")


def test_goods_without_an_exchange_rate_are_marked_and_valued_later(d):
    order = d.approved(currency="EUR", incoterm="LOCAL")
    d.receive(order, "100")
    b = d.stock()["batches"][0]
    assert (b["cost_status"], D(b["value_in"])) == ("missing", 0)
    assert d.ok(d.owner.get("/dashboard"))["stock"]["batches_without_cost"] == 1
    url = f"/stock/batches/{b['id']}/recost"
    refused(d.books.post(url), "exchange_rate_missing")
    rate = {"currency": "EUR", "rate": "150", "effective_on": TODAY.isoformat(), "source": "Test"}
    d.ok(d.owner.post("/exchange-rates", rate), 201)
    d.ok(d.books.post(url), 204)
    assert d.figures() == (100, 750_000)
    refused(d.books.post(url), "invalid_transition")
    refused(d.books.post(f"/stock/batches/{uuid4()}/recost"), "batch_not_found", 404)
    assert d.store.post(url).status_code == 403


def test_who_sees_the_value(d):
    d.buy(10, 5)
    for api in (d.store, d.keeper):
        s = d.stock(api)
        assert (s["value"], s["unit_cost"], s["batches"][0]["value_in"]) == (None, None, None)
        assert all(m["value"] is None for m in d.ok(api.get("/stock/movements"))["items"])
        assert d.ok(api.get("/dashboard"))["stock"]["value"] is None
        assert api.get("/stock/reconciliation").status_code == (200 if api is d.store else 403)
    assert D(d.stock(d.books)["value"]) == 50
    assert D(d.ok(d.books.get("/dashboard"))["stock"]["value"]) == 50
    assert d.marketer.get("/stock").status_code == 403


# --- Moves and hold ---


def test_goods_on_hold_cannot_leave_before_a_quality_decision(d):
    order = d.approved(incoterm="LOCAL")
    item = {"order_item_id": order["items"][0]["id"], "received": "10", "hold": True, "lot": "L-7"}
    body = {"order_id": order["id"], "received_on": TODAY.isoformat(), "items": [item]}
    d.ok(d.store.post("/receipts", body, headers=key()), 201)
    s = d.stock()
    assert (s["places"][0]["bin_code"], s["places"][0]["lot"], D(s["available"])) == ("HOLD", "L-7", 0)
    assert d.reserve(1, status=409)["code"] == "not_enough_stock"
    move = {
        "batch_id": s["places"][0]["batch_id"], "from_bin_id": d.bin("HOLD"), "to_bin_id": d.bin(), "quantity": "6",
    }  # fmt: skip
    refused(d.keeper.post("/stock/moves", move, headers=key()), "permission_denied", 403)
    once = key()
    for _ in range(2):  # A repeated click moves once
        moved = d.ok(d.store.post("/stock/moves", move, headers=once), 201)
    assert (D(moved["available"]), D(moved["blocked"])) == (6, 4)
    refused(d.store.post("/stock/moves", move, headers=key()), "not_enough_stock")
    back = {**move, "from_bin_id": move["to_bin_id"], "to_bin_id": move["from_bin_id"], "quantity": "1"}
    d.ok(d.keeper.post("/stock/moves", back, headers=key()), 201)
    assert d.figures() == (10, 500)
    d.balanced()


def test_moves_name_known_places(d):
    d.buy(10, 1)
    other = d.warehouse("MSA")
    batch = d.stock()["batches"][0]["id"]
    move = {"batch_id": batch, "from_bin_id": d.bin(), "to_bin_id": d.bin("HOLD"), "quantity": "1"}
    for patch, code in (
        ({"from_bin_id": str(uuid4())}, "bin_not_found"),
        ({"to_bin_id": d.bin("MAIN", other)}, "bin_not_found"),  # Between warehouses goods need a transfer
        ({"batch_id": str(uuid4())}, "batch_not_found"),
    ):
        refused(d.store.post("/stock/moves", {**move, **patch}, headers=key()), code, 404)
    assert d.store.post("/stock/moves", move).status_code == 422  # No idempotency key


def test_places_in_use_cannot_be_closed(d):
    w = d.ok(d.store.post(f"/warehouses/{d.w['id']}/bins", {"code": "a-02"}), 201)
    extra = d.bin("A-02", w)
    refused(d.store.post(f"/warehouses/{d.w['id']}/bins", {"code": "A-02"}), "duplicate_code")
    url = f"/warehouses/{d.w['id']}/bins"
    refused(d.store.patch(f"{url}/{d.bin('HOLD')}", {"is_active": False}), "last_bin")
    d.buy(10, 1)
    refused(d.store.patch(f"{url}/{d.bin()}", {"is_active": False}), "bin_in_use")
    refused(d.store.patch(f"/warehouses/{d.w['id']}", {"is_active": False, "version": 1}), "warehouse_in_use")
    refused(d.store.patch(f"/warehouses/{d.w['id']}", {"name": "New", "version": 9}), "stale_version")
    # An adjustment that was submitted before the bin was closed must not put goods there.
    batch = d.stock()["batches"][0]["id"]
    a = d.adjust("found", [{"batch_id": batch, "bin_id": extra, "quantity": "1"}])
    d.ok(d.store.patch(f"{url}/{extra}", {"is_active": False}))
    assert d.approve(a, status=409)["code"] == "bin_closed"
    move = {"batch_id": batch, "from_bin_id": d.bin(), "to_bin_id": extra, "quantity": "1"}
    refused(d.store.post("/stock/moves", move, headers=key()), "bin_closed")
    empty = d.warehouse("MSA")
    d.ok(d.owner.patch(f"/warehouses/{empty['id']}", {"is_active": False, "version": 1}))
    assert d.reserve(1, warehouse=empty, status=409)["code"] == "warehouse_closed"
    refused(
        d.store.patch(f"/warehouses/{uuid4()}", {"name": "New", "version": 1}), "warehouse_not_found", 404
    )
    body = {"branch_id": d.w["branch_id"], "code": "nbo", "name": "Again"}
    refused(d.owner.post("/warehouses", body), "duplicate_code")
    refused(d.owner.post("/warehouses", {**body, "branch_id": str(uuid4())}), "branch_not_found", 404)
    assert d.keeper.post("/warehouses", body).status_code == 403


# --- Reservations ---


def test_reservations_take_what_expires_first_then_the_oldest(d):
    order = d.approved(items=[d.line(quantity="30")], incoterm="LOCAL")
    line = {"order_item_id": order["items"][0]["id"], "received": "10"}
    for days, expires in ((3, None), (2, (TODAY + timedelta(days=60)).isoformat()), (1, YESTERDAY)):
        body = {
            "order_id": order["id"], "received_on": (TODAY - timedelta(days=days)).isoformat(),
            "items": [{**line, "expires_on": expires}],
        }  # fmt: skip
        d.ok(d.store.post("/receipts", body, headers=key()), 201)
    s = d.stock()
    assert (D(s["blocked"]), D(s["available"])) == (10, 20)  # The expired ten
    r = d.reserve(12)
    dated = next(p["batch_number"] for p in s["places"] if p["expires_on"] and not p["is_expired"])
    plain = next(p["batch_number"] for p in s["places"] if not p["expires_on"])
    assert set(r["places"]) == {f"10 from MAIN, batch {dated}", f"2 from MAIN, batch {plain}"}
    assert d.reserve(9, status=409)["available"] == "8.000000"
    assert D(d.stock()["available"]) == 8
    d.balanced()


def test_reserved_goods_stay_until_released(d):
    d.buy(10, 1)
    sales = d.world.api(d.world.member("sales_representative"))
    r = d.reserve(8, api=sales)
    assert d.take(3, status=409)["code"] == "not_enough_stock"
    assert d.keeper.post(f"/reservations/{r['id']}/release", WHY).status_code == 403
    other = d.world.api(d.world.member("sales_representative"))
    refused(other.post(f"/reservations/{r['id']}/release", WHY), "permission_denied", 403)
    d.ok(sales.post(f"/reservations/{r['id']}/release", WHY))
    refused(sales.post(f"/reservations/{r['id']}/release", WHY), "invalid_transition")
    second = d.reserve(8, api=sales)
    d.ok(d.store.post(f"/reservations/{second['id']}/release", WHY))  # A manager may
    refused(d.store.post(f"/reservations/{uuid4()}/release", WHY), "reservation_not_found", 404)
    assert d.reserve(1, status=422, expires_on=YESTERDAY)["code"] == "past_date"
    assert d.reserve(1, status=404, variant_id=str(uuid4()))["code"] == "unknown_product"
    assert d.reserve(1, status=404, customer_id=str(uuid4()))["code"] == "customer_not_found"
    d.take(10)
    assert d.figures() == (0, 0)


def test_reservations_expire(d):
    d.buy(10, 1)
    r = d.reserve(4, expires_on=TODAY.isoformat())
    d.reserve(3)
    for day, gone in ((TODAY, 0), (TODAY + timedelta(days=1), 1), (TODAY + timedelta(days=1), 0)):
        with uow("app", tenant_id=d.world.tenant_id) as db:
            assert expire_reservations(db, d.world.tenant_id, day) == gone
    assert D(d.stock()["reserved"]) == 3
    all_ = d.ok(d.store.get("/reservations", params={"active_only": False}))["items"]
    assert {x["id"]: x["status"] for x in all_}[r["id"]] == "expired"
    d.balanced()


def test_parallel_reservations_cannot_promise_more_than_there_is(d):
    d.buy(10, 1)
    with ThreadPoolExecutor(8) as pool:
        codes = list(
            pool.map(
                lambda _: d.store.post(
                    "/reservations",
                    {"variant_id": d.variant["id"], "warehouse_id": d.w["id"], "quantity": "3",
                     "note": "Same time", "expires_on": TOMORROW},
                    headers=key(),
                ).status_code,
                range(8),
            )
        )  # fmt: skip
    assert sorted(codes) == [201] * 3 + [409] * 5
    assert D(d.stock()["available"]) == 1
    d.balanced()


# --- Adjustments ---


def test_nobody_approves_their_own_adjustment(d):
    opening = [{"variant_id": d.variant["id"], "bin_id": d.bin(), "quantity": "12", "unit_cost": "2.5"}]
    d.adjust("opening", opening, status=403)  # The store may not state what goods cost
    a = d.adjust("opening", opening, api=d.owner)
    assert d.approve(a, d.owner, 403)["code"] == "self_approval"
    assert d.figures() == (0, 0)
    assert d.keeper.post(f"/stock-adjustments/{a['id']}/approve").status_code == 403
    shown = d.ok(d.store.get("/stock-adjustments"))["items"][0]
    assert shown["can_decide"] and shown["items"][0]["unit_cost"] is None
    d.approve(a)
    assert d.approve(a, status=409)["code"] == "invalid_transition"
    assert d.figures() == (12, 30)
    d.balanced()


def test_adjustment_kinds(d):
    d.buy(100, 10)
    batch = d.stock()["batches"][0]["id"]
    line = {"batch_id": batch, "bin_id": d.bin(), "quantity": "10"}
    for n, kind in enumerate(("damage", "loss", "supplier_return", "internal_use"), 1):
        d.approve(d.adjust(kind, [line]))
        assert d.figures() == (100 - 10 * n, 1000 - 100 * n)
    d.approve(d.adjust("found", [line]))
    assert d.figures() == (70, 700)
    a = d.adjust("loss", [line], api=d.keeper)
    refused(d.store.post(f"/stock-adjustments/{a['id']}/cancel"), "permission_denied", 403)
    d.ok(d.keeper.post(f"/stock-adjustments/{a['id']}/cancel"))
    a = d.adjust("loss", [line], api=d.keeper)
    assert d.ok(d.store.post(f"/stock-adjustments/{a['id']}/reject", WHY))["status"] == "rejected"
    assert d.figures() == (70, 700)
    d.adjust("loss", [line, line], status=422)
    d.adjust("loss", [{**line, "unit_cost": "1"}], status=422)
    d.adjust("opening", [line], api=d.owner, status=422)
    assert d.adjust("loss", [{**line, "bin_id": str(uuid4())}], status=404)["code"] == "bin_not_found"
    assert d.adjust("loss", [{**line, "batch_id": str(uuid4())}], status=404)["code"] == "batch_not_found"
    refused(d.store.post(f"/stock-adjustments/{uuid4()}/approve"), "adjustment_not_found", 404)
    assert d.ok(d.store.get("/stock-adjustments", params={"open_only": True}))["items"] == []
    d.balanced()


def test_parallel_adjustments_cannot_take_the_same_goods(d):
    d.buy(10, 1)
    line = {"batch_id": d.stock()["batches"][0]["id"], "bin_id": d.bin(), "quantity": "6"}
    waiting = [d.adjust("loss", [line]) for _ in range(4)]
    with ThreadPoolExecutor(4) as pool:
        codes = list(
            pool.map(lambda a: d.second.post(f"/stock-adjustments/{a['id']}/approve").status_code, waiting)
        )
    assert sorted(codes) == [200, 409, 409, 409]
    assert d.figures() == (4, 4)
    d.balanced()


# --- Transfers ---


def test_transfer_with_a_shortage(d):
    d.buy(60, 10, days_ago=2)
    d.buy(60, 20, days_ago=1)
    msa = d.warehouse("MSA")
    t = d.transfer(msa, 100)
    refused(d.second.post(f"/transfers/{t['id']}/write-off", WHY), "invalid_transition")
    assert (
        d.arrived({"id": t["id"]}, [({"id": str(uuid4())}, 1, False)], status=409)["code"]
        == "invalid_transition"
    )
    t = d.ok(d.store.post(f"/transfers/{t['id']}/send"))
    assert [D(i["sent"]) for i in t["items"]] == [60, 40]  # The oldest first
    # Newest first, in the order it happened, although all of it is one transaction.
    assert [D(m["quantity"]) for m in d.ledger()][:4] == [40, -40, 60, -60]
    refused(d.store.post(f"/transfers/{t['id']}/send"), "invalid_transition")
    refused(d.store.post(f"/transfers/{t['id']}/cancel", WHY), "invalid_transition")
    s = d.stock()
    assert (D(s["on_hand"]), D(s["in_transit"]), D(s["value"])) == (20, 100, 1800)
    refused(d.owner.patch(f"/warehouses/{msa['id']}", {"is_active": False, "version": 1}), "warehouse_in_use")
    first, second = t["items"]
    assert d.arrived(t, [(first, 61, False)], status=409)["code"] == "more_than_sent"
    assert d.arrived(t, [({"id": str(uuid4())}, 1, False)], status=404)["code"] == "transfer_line_not_found"
    t = d.arrived(t, [(first, 55, False), (first, 5, True), (second, 30, False)])
    assert t["status"] == "in_transit"
    places = {(p["warehouse_name"], p["bin_code"], D(p["on_hand"])) for p in d.stock()["places"]}
    assert ("MSA store", "HOLD", D(5)) in places
    # Whoever sent or received cannot declare the rest lost.
    for api in (d.store,):
        refused(api.post(f"/transfers/{t['id']}/write-off", WHY), "self_approval", 403)
    assert d.keeper.post(f"/transfers/{t['id']}/write-off", WHY).status_code == 403
    d.balanced()
    t = d.ok(d.second.post(f"/transfers/{t['id']}/write-off", {"reason": "Fell off the lorry"}))
    assert (t["status"], D(t["items"][1]["lost"])) == ("received", 10)
    s = d.stock()
    # Ten lost at the oldest cost
    assert (D(s["on_hand"]), D(s["in_transit"]), D(s["value"])) == (110, 0, 1700)
    refused(d.second.post(f"/transfers/{t['id']}/write-off", WHY), "invalid_transition")
    d.balanced()


def test_transfer_requests(d):
    msa = d.warehouse("MSA")
    d.buy(10, 1, warehouse_id=d.w["id"])
    t = d.transfer(msa, 11)
    refused(d.store.post(f"/transfers/{t['id']}/send"), "not_enough_stock")
    assert d.ok(d.store.post(f"/transfers/{t['id']}/cancel", WHY))["status"] == "cancelled"
    assert d.transfer(d.w, 1, status=422)["code"] == "validation_failed"
    assert d.transfer({"id": str(uuid4())}, 1, status=404)["code"] == "warehouse_not_found"
    refused(d.store.get(f"/transfers/{uuid4()}"), "transfer_not_found", 404)
    sales = d.world.api(d.world.member("sales_representative"))
    assert d.transfer(msa, 1, api=sales, status=403)
    d.ok(d.owner.patch(f"/warehouses/{msa['id']}", {"is_active": False, "version": 1}))
    assert d.transfer(msa, 1, status=409)["code"] == "warehouse_closed"


def test_parallel_receipts_of_a_transfer(d):
    msa = d.warehouse("MSA")
    d.buy(10, 1, warehouse_id=d.w["id"])
    t = d.ok(d.store.post(f"/transfers/{d.transfer(msa, 10)['id']}/send"))
    body = {"items": [{"item_id": t["items"][0]["id"], "quantity": "6"}]}
    with ThreadPoolExecutor(4) as pool:
        codes = list(
            pool.map(
                lambda _: d.keeper.post(f"/transfers/{t['id']}/receive", body, headers=key()).status_code,
                range(4),
            )
        )
    assert sorted(codes) == [200, 409, 409, 409]
    d.balanced()


# --- Counts ---


def start(d, **extra):
    return d.ok(d.store.post("/stocktakes", {"warehouse_id": d.w["id"], **extra}), 201)


def test_a_blind_count_with_movements_meanwhile(d):
    refused(d.store.post("/stocktakes", {"warehouse_id": d.w["id"]}), "nothing_to_count")
    d.buy(100, 10, days_ago=1)
    d.buy(50, 10)
    c = start(d)
    refused(d.store.post("/stocktakes", {"warehouse_id": d.w["id"]}), "stocktake_open")
    url = f"/stocktakes/{c['id']}"
    assert all(i["expected"] is None for i in c["items"]) and c["lines"] == 2
    first, second = sorted(c["items"], key=lambda i: i["batch_number"])
    refused(d.keeper.post(f"{url}/submit"), "count_incomplete")
    c = d.ok(d.keeper.put(f"{url}/counts", {"counts": [{"line_id": first["id"], "counted": "97"}]}))
    assert all(i["expected"] is None and i["difference"] is None for i in c["items"])
    refused(
        d.keeper.put(f"{url}/counts", {"counts": [{"line_id": str(uuid4()), "counted": "1"}]}),
        "stocktake_line_not_found", 404,
    )  # fmt: skip
    d.take(20)  # After the count, so it is no difference
    # Two pieces of the second batch lie in the hold bin, unknown to the books.
    batch = next(b["id"] for b in d.stock()["batches"] if b["number"] == second["batch_number"])
    c = d.ok(d.keeper.post(f"{url}/lines", {"batch_id": batch, "bin_id": d.bin("HOLD")}), 201)
    refused(d.keeper.post(f"{url}/lines", {"batch_id": batch, "bin_id": d.bin("HOLD")}), "duplicate_line")
    extra = next(i for i in c["items"] if i["bin_code"] == "HOLD")
    counts = [{"line_id": second["id"], "counted": "50"}, {"line_id": extra["id"], "counted": "2"}]
    d.ok(d.keeper.put(f"{url}/counts", {"counts": counts}))
    refused(d.second.post(f"{url}/approve"), "invalid_transition")
    c = d.ok(d.keeper.post(f"{url}/submit"))
    assert sorted(D(i["difference"]) for i in c["items"]) == [-3, 0, 2]
    assert d.keeper.post(f"{url}/approve").status_code == 403
    d.ok(d.second.post(f"{url}/approve"))
    refused(d.second.post(f"{url}/approve"), "invalid_transition")
    assert d.figures() == (150 - 20 - 3 + 2, (150 - 20 - 3 + 2) * 10)
    d.balanced()


def test_whoever_counted_does_not_decide(d):
    d.buy(10, 1)
    c = start(d)
    url = f"/stocktakes/{c['id']}"
    d.ok(d.store.put(f"{url}/counts", {"counts": [{"line_id": c["items"][0]["id"], "counted": "9"}]}))
    d.ok(d.second.post(f"{url}/submit"))
    # Neither the one who counted nor the one who submitted
    for api in (d.store, d.second):
        refused(api.post(f"{url}/approve"), "self_approval", 403)
    c = d.ok(d.owner.post(f"{url}/return", WHY))
    assert c["status"] == "counting"
    d.reserve(10)
    d.ok(d.store.post(f"{url}/submit"))
    refused(d.owner.post(f"{url}/approve"), "not_enough_stock")  # The missing piece is promised
    assert d.ok(d.owner.post(f"{url}/cancel", WHY))["status"] == "cancelled"
    refused(d.owner.post(f"{url}/cancel", WHY), "invalid_transition")
    refused(d.owner.get(f"/stocktakes/{uuid4()}"), "stocktake_not_found", 404)
    assert d.figures() == (10, 10)
    refused(start_by_category(d, str(uuid4())), "nothing_to_count")
    d.ok(start_by_category(d, d.category["id"]), 201)


def start_by_category(d, category):
    return d.store.post("/stocktakes", {"warehouse_id": d.w["id"], "category_id": category})


# --- Lists ---


def test_reorder_levels_ageing_and_lookup(d):
    d.buy(10, 1, days_ago=100)
    d.buy(5, 1)
    ids = {"warehouse_id": d.w["id"], "variant_id": d.variant["id"]}
    rule = {**ids, "minimum": "20", "target": "50"}
    assert d.keeper.put("/stock/reorder", rule).status_code == 403
    assert d.store.put("/stock/reorder", {**rule, "target": "10"}).status_code == 422
    d.ok(d.store.put("/stock/reorder", rule), 204)
    d.approved(items=[d.line(quantity="7")])
    (low,) = d.ok(d.owner.get("/stock/reorder"))
    assert [D(low[k]) for k in ("available", "shortfall", "on_order")] == [15, 35, 7]
    assert d.ok(d.store.get("/stock/reorder"))[0]["on_order"] is None
    assert d.ok(d.owner.get("/dashboard"))["stock"]["products_low"] == 1
    d.ok(d.store.put("/stock/reorder", {**rule, "minimum": "15"}), 204)
    assert d.ok(d.owner.get("/stock/reorder")) == []
    assert len(d.ok(d.owner.get("/stock/reorder", params={"low_only": False}))) == 1
    d.ok(d.store.post("/stock/reorder/remove", ids), 204)
    refused(d.store.post("/stock/reorder/remove", ids), "rule_not_found", 404)

    (age,) = d.ok(d.owner.get("/stock/ageing"))
    assert [D(age[k]) for k in ("days_0_30", "days_31_90", "days_91_180", "days_over_180")] == [5, 0, 10, 0]

    batch = d.stock()["batches"][0]["number"]
    for code, matched in ((d.variant["sku"].lower(), "sku"), (batch, "batch")):
        found = d.ok(d.keeper.get("/stock/lookup", params={"code": code}))
        assert (found["matched"], found["variant_id"]) == (matched, d.variant["id"])
    refused(d.keeper.get("/stock/lookup", params={"code": "5901234123457"}), "unknown_code", 404)
    assert [x["sku"] for x in d.ok(d.keeper.get("/stock", params={"q": "cloth"}))["items"]] == [
        d.variant["sku"]
    ]
    assert d.ok(d.keeper.get("/stock", params={"q": "nothing like it"}))["items"] == []


def test_goods_in_transit_stay_on_the_list(d):
    msa = d.warehouse("MSA")
    d.buy(10, 1, warehouse_id=d.w["id"])
    d.ok(d.store.post(f"/transfers/{d.transfer(msa, 10)['id']}/send"))
    (row,) = d.ok(d.store.get("/stock"))["items"]
    assert (D(row["on_hand"]), D(row["in_transit"])) == (0, 10)


def test_filters_and_rights_around_transfers(d):
    msa = d.warehouse("MSA")
    d.buy(10, 1, warehouse_id=d.w["id"])
    t = d.transfer(msa, 4, api=d.keeper)
    assert [x["id"] for x in d.ok(d.owner.get("/transfers", params={"status": "requested"}))["items"]] == [
        t["id"]
    ]
    assert d.ok(d.owner.get("/transfers", params={"status": "received"}))["items"] == []
    d.reserve(2, warehouse=d.w)
    p = {"variant_id": d.variant["id"]}
    assert len(d.ok(d.owner.get("/reservations", params=p))["items"]) == 1
    assert len(d.ok(d.owner.get("/stock/movements", params={**p, "warehouse_id": d.w["id"]}))["items"]) == 1
    assert d.ok(d.owner.get("/stock/movements", params={"warehouse_id": msa["id"]}))["items"] == []
    assert d.ok(d.owner.get("/stock/ageing", params={"warehouse_id": msa["id"]})) == []
    assert len(d.ok(d.owner.get("/stock", params={"warehouse_id": d.w["id"]}))["items"]) == 1
    c = start(d)
    assert (c["status"], len(d.ok(d.owner.get("/stocktakes"))["items"])) == ("counting", 1)
    line = {"batch_id": d.stock()["batches"][0]["id"], "bin_id": d.bin()}
    d.ok(d.store.post(f"/transfers/{t['id']}/send"))
    # Somebody else's request can be cancelled by the sending side only, and only before it left.
    other = d.transfer(msa, 1, api=d.keeper)
    sales = d.world.api(d.world.member("sales_representative"))
    assert sales.post(f"/transfers/{other['id']}/cancel", WHY).status_code == 403
    d.ok(d.second.post(f"/transfers/{other['id']}/cancel", WHY))
    assert d.approve(d.adjust("loss", [{**line, "quantity": "5"}]), status=409)["code"] == "not_enough_stock"


def test_a_count_has_a_limit(d, monkeypatch):
    monkeypatch.setattr("app.domains.inventory.service.MAX_COUNT_LINES", 1)
    d.buy(1, 1)
    d.buy(1, 1)
    refused(d.store.post("/stocktakes", {"warehouse_id": d.w["id"]}), "count_too_large")


def test_a_closed_bin_cannot_join_a_count(d):
    w = d.ok(d.store.post(f"/warehouses/{d.w['id']}/bins", {"code": "OLD"}), 201)
    d.buy(1, 1)
    c = start(d)
    d.ok(d.store.patch(f"/warehouses/{d.w['id']}/bins/{d.bin('OLD', w)}", {"is_active": False}))
    line = {"batch_id": d.stock()["batches"][0]["id"], "bin_id": d.bin("OLD", w)}
    refused(d.keeper.post(f"/stocktakes/{c['id']}/lines", line), "bin_closed")


def test_a_loss_is_approved_by_one_of_the_two_sides(d):
    """Somebody may see everything and still approve for another branch only."""
    msa, ksm = d.warehouse("MSA"), d.warehouse("KSM")
    d.buy(10, 1, warehouse_id=d.w["id"])
    t = d.ok(d.store.post(f"/transfers/{d.transfer(msa, 4)['id']}/send"))
    address = d.world.member("auditor")
    roles = [
        {"role_id": str(d.world.roles["auditor"]), "scope_type": "tenant"},
        {
            "role_id": str(d.world.roles["warehouse_manager"]),
            "scope_type": "branch",
            "branch_id": ksm["branch_id"],
        },
    ]
    d.ok(d.owner.put(f"/memberships/{d.world.membership_id(address)}/roles", {"roles": roles}))
    outsider = d.world.api(address)
    assert not d.ok(outsider.get(f"/transfers/{t['id']}"))["can_write_off"]
    refused(outsider.post(f"/transfers/{t['id']}/write-off", WHY), "permission_denied", 403)


# --- Isolation ---


def test_a_branch_sees_its_own_warehouse_only(d):
    msa = d.warehouse("MSA")
    d.buy(10, 1, warehouse_id=d.w["id"])
    coast = d.world.api(d.world.member("warehouse_manager", branch=UUID(msa["branch_id"])))
    assert [w["id"] for w in d.ok(coast.get("/warehouses"))] == [msa["id"]]
    assert d.ok(coast.get("/stock"))["items"] == []
    s = d.stock(coast)
    assert (D(s["on_hand"]), s["places"], s["in_transit"], s["value"]) == (0, [], None, None)
    assert d.ok(coast.get("/stock/movements"))["items"] == []
    assert d.reserve(1, api=coast, status=404)["code"] == "warehouse_not_found"
    batch = d.stock()["batches"][0]["id"]
    line = {"batch_id": batch, "bin_id": d.bin(), "quantity": "1"}
    d.adjust("loss", [line], api=coast, status=404)
    a = d.adjust("loss", [line])
    refused(coast.post(f"/stock-adjustments/{a['id']}/approve"), "adjustment_not_found", 404)
    r = d.reserve(1)
    refused(coast.post(f"/reservations/{r['id']}/release", WHY), "reservation_not_found", 404)
    c = start(d)
    refused(coast.get(f"/stocktakes/{c['id']}"), "stocktake_not_found", 404)
    # They may ask for goods, but the other side sends them. Then they see and receive the transfer.
    t = d.transfer(msa, 5, api=coast)
    assert coast.post(f"/transfers/{t['id']}/send").status_code == 403
    t = d.ok(d.store.post(f"/transfers/{t['id']}/send"))
    d.arrived(t, [(t["items"][0], 5, False)], api=coast)
    assert D(d.stock(coast)["on_hand"]) == 5
    third = d.warehouse("KSM")
    hidden = d.transfer(third, 1)
    refused(coast.get(f"/transfers/{hidden['id']}"), "transfer_not_found", 404)
    body = {
        "from_warehouse_id": d.w["id"], "to_warehouse_id": third["id"],
        "lines": [{"variant_id": d.variant["id"], "quantity": "1"}],
    }  # fmt: skip
    assert coast.post("/transfers", body).status_code == 403


def test_other_tenants_stock_looks_missing(d):
    o = Depot()
    o.buy(10, 1)
    msa = o.warehouse("MSA")
    batch = o.stock()["batches"][0]["id"]
    line = {"batch_id": batch, "bin_id": o.bin(), "quantity": "1"}
    a, r, t, c = o.adjust("loss", [line]), o.reserve(1), o.transfer(msa, 1), start(o)
    d.buy(3, 1)
    mine = {"batch_id": d.stock()["batches"][0]["id"], "bin_id": d.bin(), "quantity": "1"}
    for api_call, code in (
        (d.owner.get(f"/stock/{o.variant['id']}"), "unknown_product"),
        (d.owner.get(f"/transfers/{t['id']}"), "transfer_not_found"),
        (d.owner.post(f"/transfers/{t['id']}/send"), "transfer_not_found"),
        (d.owner.get(f"/stocktakes/{c['id']}"), "stocktake_not_found"),
        (d.owner.post(f"/reservations/{r['id']}/release", WHY), "reservation_not_found"),
        (d.owner.post(f"/stock-adjustments/{a['id']}/approve"), "adjustment_not_found"),
        (d.owner.post(f"/stock/batches/{batch}/recost"), "batch_not_found"),
        (d.owner.post(f"/warehouses/{o.w['id']}/bins", {"code": "X"}), "warehouse_not_found"),
        (
            d.owner.get("/stock/lookup", params={"code": o.stock()["batches"][0]["number"] + "X"}),
            "unknown_code",
        ),
    ):
        refused(api_call, code, 404)
    d.adjust("loss", [{**mine, "batch_id": batch}], status=404)
    d.adjust("loss", [{**mine, "bin_id": o.bin()}], status=404)
    d.adjust("loss", [line], warehouse=o.w, status=404)
    d.transfer(msa, 1, status=404)
    order = d.approved(incoterm="LOCAL")
    d.receive(order, "1", warehouse_id=o.w["id"], status=404)
    assert o.figures() == (10, 10) and d.figures() == (3, 3)


def test_the_database_keeps_the_rules_too(d):
    d.buy(10, 1)
    d.reserve(5)
    for statement in (
        "UPDATE stock_movements SET quantity = 0",
        "DELETE FROM stock_movements",
        "DELETE FROM stock_balances",
        "UPDATE stock_batches SET quantity_in = 1",
        "UPDATE stock_adjustment_items SET quantity = 1",
        "UPDATE stock_balances SET on_hand = 4",
        "UPDATE stock_items SET quantity = 0",
        "UPDATE stock_items SET value = -1",
    ):
        with pytest.raises(DBAPIError), uow("app", tenant_id=d.world.tenant_id) as db:
            db.execute(text(statement))


def test_the_reconciliation_notices_a_difference(d):
    d.buy(10, 1)
    for change, back, kinds in (
        (
            "UPDATE stock_balances SET on_hand = 9",
            "UPDATE stock_balances SET on_hand = 10",
            {"places", "bin"},
        ),
        (
            "UPDATE stock_items SET value = 9",
            "UPDATE stock_items SET value = 10",
            {"ledger_value", "fifo_value"},
        ),
        ("UPDATE stock_balances SET reserved = 1", "UPDATE stock_balances SET reserved = 0", {"reserved"}),
    ):
        with uow("app", tenant_id=d.world.tenant_id) as db:
            db.execute(text(change))
        assert {p["kind"] for p in d.ok(d.owner.get("/stock/reconciliation"))["problems"]} == kinds
        with uow("app", tenant_id=d.world.tenant_id) as db:
            db.execute(text(back))
    d.balanced()


# --- Everything together ---


@pytest.mark.parametrize("method", ["fifo", "weighted_average"])
def test_books_balance_after_any_mixture_of_steps(method):
    d = Depot(method)
    msa = d.warehouse("MSA")
    random = Random(20261229)
    shipments, sent, done = [], [], {"refused": 0, "done": 0}

    def attempt(response):
        done["done" if response.status_code < 300 else "refused"] += 1
        assert response.status_code < 500 and response.status_code != 422, response.text
        return response.json() if response.status_code < 300 else None

    def places():
        return d.stock()["places"]

    for _ in range(70):
        kind = random.choice(("buy", "ship", "land", "take", "take", "found", "move", "reserve", "release", "send",
                              "arrive", "lose", "count"))  # fmt: skip
        quantity = str(random.randint(1, 40)) + random.choice(("", ".25", ".3333"))
        spot = random.choice(places() or [None])
        if kind == "buy":
            d.buy(quantity, f"{random.randint(1, 99)}.{random.randint(10, 99)}", random.randint(0, 9),
                  warehouse_id=random.choice((d.w, msa))["id"])  # fmt: skip
        elif kind == "ship":
            order = d.approved(items=[d.line(quantity="50", price="13.37")])
            s = d.arrive(d.shipment([(order, "50", None)]))
            d.receive(order, "20", shipment_id=s["id"], warehouse_id=d.w["id"])
            d.receive(order, "29", rejected="3", shipment_id=s["id"], warehouse_id=msa["id"])
            shipments.append(s)
        elif kind == "land" and shipments:
            s = random.choice(shipments)
            if not d.ok(d.buyer.get(f"/shipments/{s['id']}"))["costing_open"]:
                d.ok(d.books.post(f"/shipments/{s['id']}/costing/reopen", WHY))
            d.cost(s, "clearance", f"{random.randint(1, 900)}.{random.randint(10, 99)}")
            landed = d.submit(s, treatment=random.choice(("absorb", "expense")), note="Some were wet")
            d.ok(d.books.post(f"/landed-costs/{landed['id']}/approve"))
        elif kind in ("take", "found") and spot:
            w = d.w if spot["warehouse_id"] == d.w["id"] else msa
            everything = random.random() < 0.3 and spot["on_hand"]
            item = {"batch_id": spot["batch_id"], "bin_id": spot["bin_id"],
                    "quantity": str(D(everything or quantity).normalize().quantize(D("0.0001")))}  # fmt: skip
            a = d.adjust("found" if kind == "found" else "loss", [item], warehouse=w)
            attempt(d.second.post(f"/stock-adjustments/{a['id']}/approve"))
        elif kind == "move" and spot:
            w = d.w if spot["warehouse_id"] == d.w["id"] else msa
            target = d.bin("HOLD" if spot["bin_code"] == "MAIN" else "MAIN", w)
            body = {"batch_id": spot["batch_id"], "from_bin_id": spot["bin_id"], "to_bin_id": target,
                    "quantity": quantity}  # fmt: skip
            attempt(d.store.post("/stock/moves", body, headers=key()))
        elif kind == "reserve":
            body = {"variant_id": d.variant["id"], "warehouse_id": d.w["id"], "quantity": quantity,
                    "note": "Mixture", "expires_on": TOMORROW}  # fmt: skip
            attempt(d.store.post("/reservations", body, headers=key()))
        elif kind == "release":
            for r in d.ok(d.store.get("/reservations"))["items"][:1]:
                attempt(d.store.post(f"/reservations/{r['id']}/release", WHY))
        elif kind == "send":
            t = attempt(d.store.post(f"/transfers/{d.transfer(msa, quantity)['id']}/send"))
            sent += [t] if t else []
        elif kind in ("arrive", "lose") and sent:
            t = d.ok(d.store.get(f"/transfers/{sent[-1]['id']}"))
            parts = [(i, D(i["open"]), random.random() < 0.3) for i in t["items"] if D(i["open"]) > 0]
            if kind == "arrive":
                half = [(i, (q / 2).quantize(D("0.0001")), h) for i, q, h in parts]
                parts = [p for p in (parts if random.random() < 0.6 else half) if p[1] > 0]
                d.arrived(t, parts)
            else:
                attempt(d.second.post(f"/transfers/{t['id']}/write-off", WHY))
            if d.ok(d.store.get(f"/transfers/{t['id']}"))["status"] == "received":
                sent.pop()
        elif kind == "count" and any(p["warehouse_id"] == d.w["id"] for p in places()):
            c = start(d)
            rows = [{"line_id": i["id"], "counted": str(random.randint(0, 30))} for i in c["items"]]
            d.ok(d.keeper.put(f"/stocktakes/{c['id']}/counts", {"counts": rows}))
            d.ok(d.keeper.post(f"/stocktakes/{c['id']}/submit"))
            if attempt(d.second.post(f"/stocktakes/{c['id']}/approve")) is None:
                d.ok(d.second.post(f"/stocktakes/{c['id']}/cancel", WHY))
        d.balanced()
    assert done["done"] > 15 and done["refused"] > 2, done
    # What was paid for all batches is in stock or was expensed. Nothing appeared or vanished.
    with uow("app", tenant_id=d.world.tenant_id) as db:
        paid, kept = db.execute(
            text(
                "SELECT (SELECT sum(value_in) FROM stock_batches), (SELECT sum(value + expense) FROM stock_movements)"
            )
        ).one()
    assert paid == kept
