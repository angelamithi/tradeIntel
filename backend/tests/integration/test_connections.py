"""Phase 7: the sandboxes of the tax authority and of payment providers."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import uow
from app.domains.connections import fiscal as fiscal_service
from app.integrations import fiscal, payments
from app.workers.outbox import relay_once
from tests.integration.helpers import owner_engine
from tests.integration.test_purchasing import WHY
from tests.integration.test_sales import Shop


def work():
    while relay_once(50):
        pass


class Linked(Shop):
    def __init__(self, **kw):
        super().__init__(tax=True, **kw)
        self.terms()

    @staticmethod
    def ok(r, status=200):
        assert status is None or r.status_code == status, r.text
        return r.json() if r.content else None

    # Tax authority

    def activate(self, codes=True, on=True):
        self.ok(self.owner.put("/fiscal-connection", {"is_active": on}))
        if codes:
            self.code("B", tax_code="STD")
            self.code("MF.001", variant_id=self.variant["id"])

    def code(self, code, status=204, **target):
        return self.ok(self.owner.put("/fiscal-codes", {"code": code, **target}), status)

    def submissions(self):
        work()
        return {x["document_number"]: x for x in self.ok(self.books.get("/fiscal-submissions"))["items"]}

    # Payments

    def connect(self, **extra):
        return self.ok(self.owner.post("/payment-connections", {"name": "Paybill test", **extra}), 201)

    def send(self, c, status=200, secret=None, at=None, raw=None, header=None, tenant=None, **message):
        body = raw or json.dumps(self.message(**message)).encode()
        now = at or datetime.now(UTC)
        sign = payments.sign(secret or c["secret"], body, now) if header is None else header
        url = f"/api/v1/webhooks/payments/{tenant or self.world.tenant_id}/{c['id']}"
        headers = {"X-TI-Signature": sign, "Content-Type": "application/json"}
        r = self.books.http.post(url, content=body, headers=headers)
        assert r.status_code == status, r.text
        return r.json()

    @staticmethod
    def message(amount="100.00", account_reference="", transaction_id=None, currency="KES", **extra):
        return {
            "transaction_id": transaction_id or f"SFAKE{uuid4().hex[:8]}", "amount": amount, "currency": currency,
            "account_reference": account_reference, "paid_at": datetime.now(UTC).isoformat(), **extra,
        }  # fmt: skip

    def notices(self, **params):
        work()
        return self.ok(self.books.get("/payment-notices", params=params))["items"]


@pytest.fixture
def s():
    return Linked()


# --- Tax authority --------------------------------------------------------------------------------------


def test_nothing_is_submitted_without_a_connection(s):
    s.sold("1")
    assert s.submissions() == {}
    assert s.ok(s.books.get("/fiscal-connection"))["is_active"] is False


def test_an_invoice_goes_to_the_sandbox_and_stays_without_a_tax_reference(s):
    s.activate()
    _, delivery, i = s.sold("5")
    got = s.submissions()[i["number"]]
    assert (got["status"], got["is_sandbox"], got["attempts"]) == ("accepted", True, 1)
    assert got["reference"].startswith("SANDBOX-")
    # An invented answer never looks like a real one.
    assert s.inv(i)["fiscal_reference"] is None
    assert "SANDBOX" not in s.words(f"/invoices/{i['id']}/pdf")
    s.back(delivery, 1)
    n = s.decide(s.credit(i, quantity=1))
    assert s.submissions()[n["number"]]["status"] == "accepted"
    r = s.books.post(f"/fiscal-submissions/{got['id']}/retry")
    assert r.json()["code"] == "invalid_transition"


def test_missing_codes_are_named_and_can_be_added(s):
    s.activate(codes=False)
    _, delivery, i = s.sold("5")
    s.back(delivery, 1)
    n = s.decide(s.credit(i, quantity=1))
    got = s.submissions()
    assert (got[i["number"]]["status"], got[i["number"]]["problem"]) == ("failed", "codes_missing")
    assert got[i["number"]]["missing"] == [f"product {s.variant['sku']}", "tax code STD"]
    assert got[n["number"]]["problem"] == "invoice_not_accepted"  # First the invoice
    state = s.ok(s.books.get("/fiscal-connection"))
    assert state["tax_codes"] == {"STD": None} and state["products_without_code"] == [s.variant["sku"]]
    s.activate()
    for x in (i, n):
        s.ok(s.books.post(f"/fiscal-submissions/{got[x['number']]['id']}/retry"), 204)
        assert s.submissions()[x["number"]]["status"] == "accepted"
    s.code(None, tax_code="STD")
    assert s.ok(s.books.get("/fiscal-connection"))["tax_codes"] == {"STD": None}


def test_codes_are_for_known_things_only(s):
    assert s.code("A", tax_code="NOPE", status=404)["code"] == "unknown_tax_code"
    assert s.code("A", variant_id=str(uuid4()), status=404)["code"] == "variant_not_found"
    assert s.code("A", status=422)["code"] == "one_target"
    assert s.code("<b>", tax_code="STD", status=422)
    assert s.books.put("/fiscal-codes", {"code": "A", "tax_code": "STD"}).status_code == 403


def test_a_refusal_and_a_failure_of_the_provider(s, monkeypatch):
    s.activate()
    seen = []

    class Down(fiscal.Sandbox):
        def submit(self, document):
            seen.append(document)
            raise fiscal.Unreachable

    monkeypatch.setattr(fiscal_service.fiscal, "provider", lambda name: Down())
    _, _, i = s.sold("5")
    assert s.submissions()[i["number"]]["status"] == "pending"  # The outbox tries again later
    d = seen[0]
    assert (d.kind, d.number, d.seller_pin, d.net, d.tax) == ("invoice", i["number"], "P000000000X", 500, 50)
    assert [(x.item_code, x.tax_code, x.quantity, x.net) for x in d.lines] == [("MF.001", "B", 5, 500)]

    class No(fiscal.Sandbox):
        def submit(self, document):
            raise fiscal.Refused("bad_pin")

    monkeypatch.setattr(fiscal_service.fiscal, "provider", lambda name: No())
    row = s.submissions()[i["number"]]
    s.ok(s.books.post(f"/fiscal-submissions/{row['id']}/retry"), 204)
    row = s.submissions()[i["number"]]
    assert (row["status"], row["problem"], row["reference"]) == ("failed", "bad_pin", None)


def test_an_answer_of_a_real_authority_would_be_printed(s, monkeypatch):
    """No such provider exists yet. This keeps the place where its number belongs."""

    class Real(fiscal.Sandbox):
        is_sandbox = False

        def submit(self, document):
            return fiscal.Receipt("CU-0001", None)

    s.activate()
    monkeypatch.setattr(fiscal_service.fiscal, "provider", lambda name: Real())
    _, _, i = s.sold("1")
    s.submissions()
    assert s.inv(i)["fiscal_reference"] == "CU-0001"


def test_no_sandbox_in_production(s, monkeypatch):
    monkeypatch.setattr(get_settings(), "env", "production")
    r = s.owner.put("/fiscal-connection", {"is_active": True})
    assert r.json()["code"] == "provider_not_available"
    r = s.owner.post("/payment-connections", {"name": "Paybill"})
    assert r.json()["code"] == "provider_not_available"


# --- Payments -------------------------------------------------------------------------------------------


def test_a_payment_that_names_an_invoice_is_recorded(s):
    c = s.connect()
    _, _, first = s.sold("1")
    _, _, i = s.sold("5")  # 550
    assert s.send(c, amount="550.00", account_reference=i["number"].lower()) == {"status": "received"}
    n = s.notices()[0]
    assert (n["status"], n["problem"]) == ("recorded", None)
    assert D(s.inv(i)["open"]) == 0 and D(s.inv(first)["open"]) == 110  # The named one, not the oldest
    p = s.ok(s.books.get("/customer-payments"))["items"][0]
    assert (p["number"], p["reference"], p["method"]) == (n["payment_number"], n["transaction_id"], "mpesa")


def test_an_order_can_be_named_too_and_more_money_stays_as_a_deposit(s):
    c = s.connect()
    order = s.confirmed("1")
    s.send(c, amount="70", account_reference=order["number"])
    assert s.notices()[0]["status"] == "recorded" and s.account()["balance"] == -70
    _, _, i = s.sold("1")
    s.send(c, amount="300", account_reference=i["number"])
    assert s.notices()[0]["status"] == "recorded"
    assert D(s.inv(i)["open"]) == 0


def test_other_payments_wait_for_a_person(s):
    c = s.connect()
    s.send(c, account_reference="Baraka")
    s.send(c, currency="USD")
    usd, unknown = s.notices(open_only=True)
    assert (usd["problem"], unknown["problem"]) == ("other_currency", "unknown_reference")
    who = {"customer_id": s.customer["id"]}
    assert s.books.post(f"/payment-notices/{usd['id']}/assign", who).json()["code"] == "other_currency"
    s.ok(s.books.post(f"/payment-notices/{usd['id']}/ignore", WHY), 204)
    s.ok(s.books.post(f"/payment-notices/{unknown['id']}/assign", who), 204)
    assert s.account()["balance"] == -100 and s.notices(open_only=True) == []
    for x in (usd, unknown):
        for action, body in (("assign", who), ("ignore", WHY)):
            r = s.books.post(f"/payment-notices/{x['id']}/{action}", body)
            assert r.json()["code"] == "invalid_transition"
    assert s.rep.get("/payment-notices").status_code == 403


def test_a_repeated_message_counts_once(s):
    c = s.connect()
    _, _, i = s.sold("5")
    body = json.dumps(s.message(account_reference=i["number"])).encode()
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda _: s.send(c, raw=body), range(5)))
    work()
    assert len(s.notices()) == 1 and D(s.inv(i)["paid"]) == 100
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _: s.send(c, raw=body), range(3)))
    assert len(s.notices()) == 1 and D(s.inv(i)["paid"]) == 100


def test_the_same_code_entered_by_hand_before_is_not_counted_twice(s):
    c = s.connect()
    s.paid(100, method="mpesa", reference="SFAKE9")
    _, _, i = s.sold("5")
    s.send(c, transaction_id="sfake9", account_reference=i["number"])
    n = s.notices()[0]
    assert (n["status"], n["problem"]) == ("received", "duplicate_payment")


def test_only_a_fresh_genuine_signature_counts(s):
    c, other = s.connect(), Linked()
    body = json.dumps(s.message()).encode()
    now = datetime.now(UTC)
    good = payments.sign(c["secret"], body, now)
    refusals = [
        s.send(c, 401, raw=body, header=""),
        s.send(c, 401, raw=body, header="nonsense"),
        s.send(c, 401, raw=body, secret="wrong"),
        s.send(c, 401, raw=body.replace(b"100.00", b"900.00"), header=good),
        s.send(c, 401, raw=body, at=now - timedelta(minutes=6)),
        s.send(c, 401, raw=body, at=now + timedelta(minutes=6)),
        s.send(c, 401, raw=body, header=good.replace("t=", "t=1")),
        s.send(c, 401, raw=body, header=good, tenant=other.world.tenant_id),
        s.send({**c, "id": str(uuid4())}, 401, raw=body),
    ]
    s.ok(s.owner.post(f"/payment-connections/{c['id']}/close", WHY), 204)
    refusals.append(s.send(c, 401, raw=body))
    # An answer must not tell which addresses exist.
    assert len({(r["code"], r["detail"]) for r in refusals}) == 1
    assert s.notices() == [] and other.notices() == []


@pytest.mark.parametrize(
    "bad",
    [{"amount": "-5"}, {"amount": "0"}, {"amount": "1.001"}, {"currency": "kes"}, {"transaction_id": "x"},
     {"extra": 1}, {"paid_at": "2026-01-01T10:00:00"}, {"account_reference": "x" * 61}],
)  # fmt: skip
def test_signed_but_wrong_messages_are_refused(s, bad):
    c = s.connect()
    raw = json.dumps({**s.message(), **bad}).encode()
    assert s.send(c, 422, raw=raw)["code"] == "invalid_message"
    assert s.send(c, 422, raw=b"[")["code"] == "invalid_message"


def test_the_secret_is_shown_once_and_stored_encrypted(s):
    c = s.connect()
    listed = s.ok(s.owner.get("/payment-connections"))[0]
    assert "secret" not in listed and listed["address"].endswith(c["id"])
    with owner_engine().begin() as db:
        db.execute(text("ALTER TABLE payment_connections NO FORCE ROW LEVEL SECURITY"))
        stored = db.execute(
            text("SELECT secret FROM payment_connections WHERE id = :i"), {"i": c["id"]}
        ).scalar_one()
        db.execute(text("ALTER TABLE payment_connections FORCE ROW LEVEL SECURITY"))
    assert c["secret"] not in stored
    events = json.dumps(s.ok(s.owner.get("/audit-events"))["items"])
    assert "payment_connection.created" in events and c["secret"] not in events
    assert s.books.post("/payment-connections", {"name": "Mine"}).status_code == 403


def test_payments_stop_when_the_person_loses_the_right(s):
    admin = s.world.member("tenant_administrator")
    c = s.ok(s.world.api(admin).post("/payment-connections", {"name": "Paybill"}), 201)
    _, _, i = s.sold("5")
    s.ok(s.owner.post(f"/memberships/{s.world.membership_id(admin)}/suspend", WHY))
    s.send(c, account_reference=i["number"])
    n = s.notices()[0]
    assert (n["status"], n["problem"]) == ("received", "not_a_member")
    assert D(s.inv(i)["paid"]) == 0


def test_a_made_up_payment_goes_the_whole_way(s):
    c = s.connect()
    _, _, i = s.sold("1")
    url = f"/payment-connections/{c['id']}/simulate"
    s.ok(s.owner.post(url, {"amount": "110", "account_reference": i["number"]}), 204)
    n = s.notices()[0]
    assert n["status"] == "recorded" and n["transaction_id"].startswith("SANDBOX-")
    assert s.books.post(url, {"amount": "1"}).status_code == 403
    s.ok(s.owner.post(f"/payment-connections/{c['id']}/close", WHY), 204)
    assert s.owner.post(url, {"amount": "1"}).json()["code"] == "invalid_transition"
    assert s.owner.post(f"/payment-connections/{c['id']}/close", WHY).json()["code"] == "invalid_transition"
    for _ in range(9):
        s.connect()
    assert s.owner.post("/payment-connections", {"name": "More"}).json()["code"] == "too_many_connections"


def test_payments_arrive_in_the_chosen_account(s):
    s.ok(s.books.post("/accounting/start", {}), 201)
    body = {"code": "1011", "name": "Till 2", "type": "asset", "is_money": True}
    till = s.ok(s.books.post("/accounts", body), 201)
    c = s.connect(money_account_id=till["id"])
    _, _, i = s.sold("1")
    s.send(c, amount="110", account_reference=i["number"])
    work()
    s.ok(s.books.post("/accounting/post"))
    rows = {a["code"]: D(a["balance"]) for a in s.ok(s.books.get("/accounts"))}
    assert (rows["1011"], rows["1010"]) == (110, 0)


def test_other_organisations_reach_nothing(s):
    other = Linked()
    s.activate()
    c = s.connect()
    s.sold("1")
    s.send(c)
    sub, notice = next(iter(s.submissions().values())), s.notices()[0]
    for api, url, body in (
        (other.books, f"/fiscal-submissions/{sub['id']}/retry", {}),
        (other.books, f"/payment-notices/{notice['id']}/ignore", WHY),
        (other.books, f"/payment-notices/{notice['id']}/assign", {"customer_id": other.customer["id"]}),
        (other.owner, f"/payment-connections/{c['id']}/close", WHY),
        (other.owner, f"/payment-connections/{c['id']}/simulate", {"amount": "1"}),
    ):
        assert api.post(url, body).status_code == 404
    r = s.books.post(f"/payment-notices/{notice['id']}/assign", {"customer_id": other.customer["id"]})
    assert r.status_code == 404
    with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=s.world.tenant_id) as db:
        db.execute(text("UPDATE payment_notices SET amount = 1"))
