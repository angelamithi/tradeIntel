"""Phase 3: suppliers, quotes, ranking, scenarios, snapshots, export and dashboard."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.db import uow
from app.security import slow
from tests.integration.test_research import Lab

SETUP = {
    "weights": {
        "demand": 25, "margin": 25, "willingness": 15, "frequency": 10, "competition": 10, "capital": 10, "handling": 5,
    },
    "scenarios": {
        n: {"share_percent": share, "price_change_percent": price, "cost_change_percent": cost}
        for n, share, price, cost in (("conservative", "5", "-10", "10"), ("base", "10", "0", "0"), ("optimistic", "20", "5", "-5"))
    },
    "sales_tax_percent": "16", "stock_days": 45, "capital_available": "10000", "monthly_profit_target": "1000",
    "monthly_fixed_costs": "500",
}  # fmt: skip


class Market(Lab):
    def supplier(self, name="Upepo Trading", api=None):
        return self.ok((api or self.owner).post("/suppliers", {"name": name, "country_code": "CN"}), 201)

    def quote(self, supplier, variant=None, status=201, **extra):
        body = {
            "supplier_id": supplier["id"], "variant_id": (variant or self.variant)["id"],
            "quoted_on": date.today().isoformat(), "currency": "KES", "unit_code": "piece", "unit_price": "30",
            "minimum_order": "500", "incoterm": "CIF", "named_place": "Mombasa", "lead_time_days": 30,
            "extra_cost_per_unit": "5", "meets_specification": True, **extra,
        }  # fmt: skip
        return self.ok(self.owner.post("/supplier-quotes", body), status)

    def visit(self, customer=None, approve=True, days_ago=0, **observation):
        body, _ = self.submit(
            customer_id=(customer or self.customer())["id"],
            visited_at=(datetime.now(UTC) - timedelta(days=days_ago)).isoformat(),
            observations=[self.observation(**observation)],
        )
        if approve:
            self.approve(body["id"])
        return body

    def ranking(self, api=None, **params):
        return self.ok((api or self.owner).get("/opportunities", params=params))

    def setup(self, version=0, status=200, **extra):
        return self.ok(self.owner.put("/opportunities/setup", {**SETUP, "version": version, **extra}), status)


@pytest.fixture
def m() -> Market:
    return Market()


# --- Suppliers and quotes ---


def test_supplier_lifecycle(m):
    s = m.supplier()
    assert (
        m.owner.post("/suppliers", {"name": "upepo TRADING", "country_code": "CN"}).json()["code"]
        == "duplicate_name"
    )
    m.ok(m.owner.patch(f"/suppliers/{s['id']}", {"is_active": False, "version": 1}))
    assert (
        m.owner.patch(f"/suppliers/{s['id']}", {"notes": "x", "version": 1}).json()["code"] == "stale_version"
    )
    assert m.quote(s, status=409)["code"] == "supplier_archived"


def test_quote_is_converted_and_costed(m):
    s = m.supplier()
    q = m.quote(s, currency="USD", unit_code="carton", unit_price="50", minimum_order="10")
    # No exchange rate: the cost is unknown, not zero or guessed.
    assert (q["price_per_unit"], q["landed_cost_per_unit"], q["missing"]) == (None, None, ["exchange_rate"])
    rate = {"currency": "USD", "rate": "130", "effective_on": date.today().isoformat(), "source": "test"}
    m.ok(m.owner.post("/exchange-rates", rate), 201)
    q = m.ok(m.owner.get("/supplier-quotes")).get("items")[0]
    # 50 x 130 / 200 = 32.50, plus 5 for the rest; 10 cartons are 2000 pieces.
    assert (D(q["price_per_unit"]), D(q["landed_cost_per_unit"])) == (D("32.5"), D("37.5"))
    assert (D(q["minimum_order_units"]), D(q["minimum_order_cost"])) == (D(2000), D(75000))


def test_unknown_extra_costs_make_the_total_unknown(m):
    q = m.quote(m.supplier(), extra_cost_per_unit=None)
    assert (q["landed_cost_per_unit"], q["missing"]) == (None, ["extra_costs"])
    assert m.quote(m.supplier("Second"), extra_cost_per_unit="0")["landed_cost_per_unit"] is not None


@pytest.mark.parametrize(
    "bad",
    [
        {"unit_price": "0"}, {"minimum_order": "-1"}, {"incoterm": "XXX"}, {"named_place": ""},
        {"valid_until": "2020-01-01"}, {"extra_cost_per_unit": "-1"}, {"lead_time_days": 9999}, {"unit_price": "NaN"},
        {"quoted_on": "2099-01-01"}, {"unit_code": "nonsense"},
    ],
)  # fmt: skip
def test_bad_quotes_are_refused(m, bad):
    m.quote(m.supplier(), status=422, **bad)


def test_comparison_ranks_by_landed_cost_and_finds_equivalents(m):
    cheap_price, cheap_landed, wrong = (
        m.supplier("Ex works"),
        m.supplier("Delivered"),
        m.supplier("Wrong grade"),
    )
    m.quote(cheap_price, unit_price="20", extra_cost_per_unit="25", incoterm="EXW")
    m.quote(cheap_landed, unit_price="38", extra_cost_per_unit="2", incoterm="DDP")
    m.quote(wrong, unit_price="10", extra_cost_per_unit="1", meets_specification=False)
    twin = m.make_variant("MF-TWIN")
    other = m.make_variant("MF-OTHER", attributes={"gsm": 200, "length_cm": 40, "width_cm": 40})
    m.quote(cheap_landed, twin, unit_price="39", extra_cost_per_unit="3")
    m.quote(cheap_landed, other, unit_price="1", extra_cost_per_unit="1")
    m.quote(cheap_landed, unit_price="1", quoted_on="2020-01-01", valid_until="2020-02-01")
    c = m.ok(m.owner.get("/supplier-quotes/compare", params={"variant_id": m.variant["id"]}))
    rows = [
        (
            q["supplier_name"],
            D(q["landed_cost_per_unit"]),
            q["is_equivalent_product"],
            D(q["difference_percent"]),
        )
        for q in c["quotes"]
    ]
    assert rows == [
        ("Wrong grade", D(11), False, D("-72.5")),
        ("Delivered", D(40), False, D(0)),
        ("Delivered", D(42), True, D(5)),
        ("Ex works", D(45), False, D("12.5")),
    ]
    assert len(c["matched_on"]) == 3


def test_quotes_are_history(m):
    q = m.quote(m.supplier())
    with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=m.world.tenant_id) as db:
        db.execute(text("UPDATE supplier_quotes SET unit_price = 1"))
    m.ok(m.owner.post(f"/supplier-quotes/{q['id']}/withdraw", {"reason": "Entered twice"}))
    again = m.owner.post(f"/supplier-quotes/{q['id']}/withdraw", {"reason": "Entered twice"})
    assert again.json()["code"] == "invalid_transition"
    assert m.ranking()["items"] == []


# --- Ranking ---


def test_ranking_end_to_end_by_hand(m):
    m.setup()
    m.quote(m.supplier())  # 35 per piece, 500 pieces, 30 days
    # With 16 % tax: 58 and 69.60 are 50 and 60 net. One more without tax at 55.
    m.visit(
        buying_price="58",
        monthly_demand="1000",
        willingness=5,
        purchase_frequency="weekly",
        commitment="verbal",
    )
    m.visit(
        buying_price="69.60",
        monthly_demand="3",
        unit_code="carton",
        willingness=3,
        purchase_frequency="monthly",
    )
    m.visit(buying_price="55", tax_basis="excluded", willingness=4)
    m.ok(m.owner.put(f"/opportunities/ratings/{m.variant['id']}", {"competition": 2, "handling": 4}))
    r = m.ranking()["items"][0]
    # The carton price of 69.60 is 0.30 net per piece, so sorted prices are 0.30, 50 and 55.
    assert (D(r["net_price"]), r["priced_businesses"], r["price_level"]) == (D(50), 3, "retail")
    assert (D(r["monthly_demand"]), r["demand_businesses"]) == (D(1600), 2)
    assert (D(r["unit_cost"]), D(r["margin_percent"]), D(r["markup_percent"])) == (D(35), D(30), D("42.9"))
    points = {c["name"]: D(c["points"]) for c in r["components"]}
    # Base: 160 pieces, profit 2400; 75 days are 400 pieces, so the minimum of 500 counts: 17500. 13.7 % of 30.
    assert points == {
        "demand": D(100), "margin": D(60), "willingness": D(75), "frequency": D("67.5"), "competition": D(75),
        "capital": D("45.7"), "handling": D(75),
    }  # fmt: skip
    base = r["scenarios"]["base"]
    assert [D(base[k]) for k in ("units", "gross_profit", "capital_required")] == [D(160), D(2400), D(17500)]
    # Contribution 15: 500 / 15 = 33.3 and 1500 / 15 = 100.
    assert (base["break_even_units"], base["target_units"]) == (34, 100)
    # 25 + 15 + 11.25 + 6.75 + 7.5 + 4.57 + 3.75
    assert (D(r["score"]), r["coverage_percent"], r["missing"]) == (D("73.8"), 100, [])
    assert r["flags"] == ["exceeds_capital"]
    assert (r["confidence"], r["confidence_reasons"]) == ("low", ["few_businesses", "wide_prices"])
    assert r["commitments"] == {"verbal": 1, "written": 0, "deposit": 0}


def test_missing_inputs_are_flagged_not_invented(m):
    m.visit(buying_price="50", tax_basis="included")  # No tax rate has been entered
    m.visit(buying_price="50", tax_basis="unknown")
    r = m.ranking()["items"][0]
    assert r["net_price"] is None and r["unit_cost"] is None and r["scenarios"] is None
    assert set(r["flags"]) == {"prices_left_out", "no_open_quote"}
    assert len(r["missing"]) == 7 and D(r["score"]) == 0 and r["coverage_percent"] == 0


def test_only_approved_current_and_latest_answers_count(m):
    shop = m.customer()
    m.visit(shop, days_ago=9, tax_basis="excluded", buying_price="10", monthly_demand="999", willingness=1)
    m.visit(shop, days_ago=1, tax_basis="excluded", buying_price="20", monthly_demand="100", willingness=5)
    m.visit(tax_basis="excluded", buying_price="90", approve=False)
    m.visit(tax_basis="excluded", buying_price="70", days_ago=50)
    r = m.ranking(days=30)["items"][0]
    assert (r["businesses"], r["observations"]) == (1, 2)
    assert (D(r["net_price"]), D(r["monthly_demand"]), D(r["willingness"])) == (D(20), D(100), D(5))


def test_retail_and_wholesale_are_not_mixed(m):
    m.visit(tax_basis="excluded", buying_price="50")
    m.visit(tax_basis="excluded", buying_price="30", price_level="wholesale")
    r = m.ranking()["items"][0]
    assert (r["price_level"], D(r["net_price"]), r["priced_businesses"]) == ("wholesale", D(30), 1)


def test_filters(m):
    branch = m.ok(m.owner.post("/branches", {"code": "NBO", "name": "Nairobi"}), 201)["id"]
    m.visit(m.customer(branch_id=branch), tax_basis="excluded")
    m.visit(tax_basis="excluded")
    assert m.ranking(branch_id=branch)["items"][0]["businesses"] == 1
    assert m.ranking()["items"][0]["businesses"] == 2
    assert m.ranking(branch_id=str(uuid4()))["total"] == 0
    assert m.ranking(category_id=m.category["id"])["total"] == 1
    assert m.ranking(category_id=str(uuid4()))["total"] == 0


def test_setup_is_versioned_and_checked(m):
    assert m.ok(m.owner.get("/opportunities/setup"))["version"] == 0
    assert m.setup()["version"] == 1
    assert m.setup(status=409)["code"] == "stale_version"
    m.setup(1, status=422, weights={**SETUP["weights"], "demand": 30})
    swapped = {
        **SETUP["scenarios"],
        "base": SETUP["scenarios"]["optimistic"],
        "optimistic": SETUP["scenarios"]["base"],
    }
    m.setup(1, status=422, scenarios=swapped)
    assert m.setup(1, stock_days=30)["version"] == 2
    with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=m.world.tenant_id) as db:
        db.execute(text("UPDATE scoring_setups SET stock_days = 1"))


def test_snapshot_keeps_what_was_ranked(m):
    m.setup()
    m.visit(tax_basis="excluded", buying_price="50")
    snap = m.ok(m.owner.post("/opportunities/snapshots", {"name": "January shortlist"}), 201)
    m.visit(tax_basis="excluded", buying_price="90")
    m.setup(1, stock_days=10)
    kept = m.ok(m.owner.get(f"/opportunities/snapshots/{snap['id']}"))
    assert kept["ranking"] == snap["ranking"] and kept["setup"]["stock_days"] == 45
    assert kept["ranking"]["items"][0]["businesses"] == 1 and m.ranking()["items"][0]["businesses"] == 2
    row = m.ok(m.owner.get("/opportunities/snapshots"))["items"][0]
    assert (row["name"], row["products"], row["setup_version"]) == ("January shortlist", 1, 1)
    with pytest.raises(Exception, match="permission denied"), uow("app", tenant_id=m.world.tenant_id) as db:
        db.execute(text("UPDATE opportunity_snapshots SET name = 'x'"))


def test_new_lists_have_more_than_one_page(m):
    for i in range(3):
        m.quote(m.supplier(f"Supplier {i}"))
        m.ok(m.owner.post("/opportunities/snapshots", {"name": f"List {i}"}), 201)
    for path in ("/suppliers", "/supplier-quotes", "/opportunities/snapshots"):
        first = m.ok(m.owner.get(path, params={"limit": 2}))
        rest = m.ok(m.owner.get(path, params={"limit": 2, "cursor": first["next_cursor"]}))
        assert len({r["id"] for r in first["items"] + rest["items"]}) == 3 and rest["next_cursor"] is None


def test_export_is_safe_and_audited(m):
    evil = m.make_variant("EVIL", name="=HYPERLINK(1)")
    m.ok(m.owner.patch(f"/products/{m.product['id']}", {"name": "=cmd", "version": 1}))
    m.visit(variant_id=evil["id"], tax_basis="excluded", buying_price="50")
    r = m.owner.get("/opportunities/export")
    assert r.status_code == 200 and ",'=cmd" in r.text.replace('"', "") and "not confirmed orders" in r.text
    events = m.owner.get("/audit-events", params={"action": "opportunity.exported"}).json()["items"]
    assert len(events) == 1


# --- Who sees what ---


def test_costs_stay_with_people_who_may_see_them(m):
    m.quote(m.supplier("Hidden Supplier"))
    m.visit(tax_basis="excluded", buying_price="50", willingness=5)
    paths = (
        "/suppliers",
        "/supplier-quotes",
        "/opportunities",
        "/opportunities/export",
        "/opportunities/setup",
    )
    for api in (m.marketer, m.supervisor):
        assert {api.get(p).status_code for p in paths} == {403}
        d = m.ok(api.get("/dashboard"))
        assert d["opportunities"] is None and d["research"]["businesses"] == 1
        assert "Hidden" not in str(d) and "margin" not in str(d)
    auditor = m.world.api(m.world.member("auditor"))
    assert auditor.get("/opportunities").status_code == 200
    assert auditor.get("/opportunities/export").status_code == 403
    assert auditor.post("/suppliers", {"name": "New", "country_code": "KE"}).status_code == 403
    attendant = m.world.api(m.world.member("warehouse_attendant"))
    d = m.ok(attendant.get("/dashboard"))
    assert d["research"] is None and d["opportunities"] is None


def test_other_tenants_records_look_missing(m):
    other = Market()
    s, mine = other.supplier("Secret supplier"), m.supplier("Mine")
    q = other.quote(s)
    other.visit(tax_basis="excluded")
    snap = other.ok(other.owner.post("/opportunities/snapshots", {"name": "Secret list"}), 201)
    foreign = {"supplier": s["id"], "quote": q["id"], "variant": other.variant["id"], "snap": snap["id"]}

    def attempts(i):
        quote = {
            "variant_id": m.variant["id"], "quoted_on": "2026-01-01", "currency": "KES", "unit_code": "piece",
            "unit_price": "1", "minimum_order": "1", "incoterm": "LOCAL", "lead_time_days": 1,
        }  # fmt: skip
        return [
            m.owner.patch(f"/suppliers/{i['supplier']}", {"name": "Hacked", "version": 1}),
            m.owner.post(f"/supplier-quotes/{i['quote']}/withdraw", {"reason": "testing isolation"}),
            m.owner.post("/supplier-quotes", {**quote, "supplier_id": i["supplier"]}),
            m.owner.post(
                "/supplier-quotes", {**quote, "supplier_id": mine["id"], "variant_id": i["variant"]}
            ),
            m.owner.get("/supplier-quotes/compare", params={"variant_id": i["variant"]}),
            m.owner.put(f"/opportunities/ratings/{i['variant']}", {"competition": 1, "handling": 1}),
            m.owner.get(f"/opportunities/snapshots/{i['snap']}"),
        ]

    found, missing = attempts(foreign), attempts({k: str(uuid4()) for k in foreign})
    assert [r.status_code for r in found] == [404] * len(found)
    assert [r.json()["detail"] for r in found] == [r.json()["detail"] for r in missing]
    for path in (
        "/suppliers",
        "/supplier-quotes",
        "/opportunities",
        "/opportunities/snapshots",
        "/opportunities/export",
    ):
        assert "Secret" not in m.owner.get(path).text
    assert m.ranking()["total"] == 0
    d = m.ok(m.owner.get("/dashboard", params={"category_id": other.category["id"]}))
    assert d["research"]["businesses"] == 0 and d["opportunities"]["ranked"] == 0


def test_base_currency_is_fixed_once_amounts_exist(m):
    tenant = m.ok(m.owner.get("/tenants/current"))
    changed = m.ok(m.owner.patch("/tenants/current", {"base_currency": "UGX", "version": tenant["version"]}))
    changed = m.ok(m.owner.patch("/tenants/current", {"base_currency": "KES", "version": changed["version"]}))
    m.quote(m.supplier())
    body = {"base_currency": "USD", "name": "Renamed Ltd", "version": changed["version"]}
    assert m.owner.patch("/tenants/current", body).json()["code"] == "base_currency_in_use"
    assert m.ok(m.owner.patch("/tenants/current", {**body, "base_currency": "KES"}))["name"] == "Renamed Ltd"


# --- Dashboard ---


def test_dashboard_counts(m):
    shop = m.customer()
    m.visit(shop, willingness=5, commitment="deposit")
    m.visit(shop, days_ago=8, willingness=4, commitment="deposit")
    m.visit(willingness=2)
    m.visit(approve=False)
    d = m.ok(m.owner.get("/dashboard"))["research"]
    assert (d["approved"], d["waiting"], d["businesses"], d["interested_businesses"]) == (3, 1, 2, 1)
    assert d["commitments"] == {"verbal": 0, "written": 0, "deposit": 1}
    assert sum(w["businesses"] for w in d["weeks"]) == 3 and not d["own_only"]
    assert (d["prices"][0]["businesses"], D(d["prices"][0]["median"])) == (2, D(50))


def test_slow_dashboard_is_kept_for_one_person_and_their_rights(m, monkeypatch):
    monkeypatch.setattr(slow, "SLOW_SECONDS", 0)
    seen = lambda api: m.ok(api.get("/dashboard"))  # noqa: E731
    before = seen(m.owner)
    m.visit()
    assert seen(m.owner) == before
    assert seen(m.supervisor)["research"]["businesses"] == 1  # Not the owner's copy
    assert m.owner.get("/dashboard", params={"days": 30}).json()["research"]["businesses"] == 1
    m.world.member("auditor")
    m.ok(
        m.owner.put(
            "/ai/settings", {"version": 0, "enabled": False, "share_remarks": False, "monthly_token_limit": 0}
        )
    )
    assert seen(m.owner)["research"]["businesses"] == 1  # Access version changed


def test_slow_ranking_is_kept_until_the_assumptions_change(m, monkeypatch):
    monkeypatch.setattr(slow, "SLOW_SECONDS", 0)
    seen = lambda api: m.ok(api.get("/opportunities"))  # noqa: E731
    m.visit()
    before = seen(m.owner)
    assert before["items"][0]["businesses"] == 1
    m.visit()
    assert seen(m.owner) == before
    assert (
        seen(m.world.api(m.world.member("procurement_officer")))["items"][0]["businesses"] == 2
    )  # Not the owner's copy
    m.setup()
    assert seen(m.owner)["items"][0]["businesses"] == 2


def test_dashboard_of_a_marketer_shows_own_work_only(m):
    m.visit()
    second = m.world.api(m.world.member("field_marketer", mfa=False))
    assert m.ok(second.get("/dashboard"))["research"]["approved"] == 0
    own = m.ok(m.marketer.get("/dashboard"))["research"]
    assert (own["approved"], own["own_only"]) == (1, True)


def test_dashboard_follows_branch_scope(m):
    nbo = m.ok(m.owner.post("/branches", {"code": "NBO", "name": "Nairobi"}), 201)["id"]
    m.visit(m.customer(branch_id=nbo))
    m.visit()
    lead = m.world.api(m.world.member("research_supervisor", branch=nbo, mfa=False))
    d = m.ok(lead.get("/dashboard"))
    assert d["research"]["businesses"] == 1 and d["opportunities"] is None
