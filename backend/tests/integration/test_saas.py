"""Phase 8: plans, parts that are switched off, charges, support access, health and incidents."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import uow
from app.domains.platform import health
from app.main import app
from app.workers import celery_app
from app.workers.outbox import relay_once
from tests.integration.helpers import Api, mails, make_world, owner_engine, platform_admin, unique
from tests.integration.test_accounting import Books
from tests.integration.test_connections import Linked
from tests.integration.test_purchasing import TODAY, WHY

PLAN = {"seat_limit": 3, "storage_mb": 50, "ai_monthly_tokens": 1000, "modules_off": []}


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def owner_sql(statement, **values):
    engine = owner_engine()
    with engine.begin() as conn:
        out = conn.execute(text(statement), values)
        out = out.all() if out.returns_rows else out.rowcount
    engine.dispose()
    return out


@pytest.fixture
def admin():
    return Api().login(platform_admin()[0])


def patch(admin, world, **changes):
    t = ok(admin.get(f"/platform/tenants/{world.tenant_id}"))
    body = {
        "version": t["subscription_version"], "plan_code": t["plan_code"], "seat_limit": t["seat_limit"],
        "storage_mb": t["storage_mb"], "ai_monthly_tokens": t["ai_monthly_tokens"],
        "modules_off": t["modules_off"], **changes,
    }  # fmt: skip
    return admin.put(f"/platform/tenants/{world.tenant_id}/subscription", body)


# --- Plans ---


def test_a_plan_gives_its_limits_once(admin):
    code = f"p{uuid4().hex[:8]}"
    plan = ok(admin.post("/platform/plans", {"code": code, "name": "Small", **PLAN}), 201)
    assert plan["monthly_price"] is None, "no price is made up"
    assert (
        admin.post("/platform/plans", {"code": code, "name": "Again", **PLAN}).json()["code"] == "code_taken"
    )
    body = {"name": "Kiosk", "slug": unique("co"), "owner_email": "o@co.example", "plan_code": code}
    t = ok(admin.post("/platform/tenants", body), 201)
    assert (t["seat_limit"], t["storage_mb"], t["ai_monthly_tokens"]) == (3, 50, 1000)

    # A later change of the plan does not reach back.
    new = {"name": "Small", **PLAN, "seat_limit": 9, "version": 1}
    assert ok(admin.put(f"/platform/plans/{code}", new))["seat_limit"] == 9
    assert admin.put(f"/platform/plans/{code}", new).json()["code"] == "stale_version"
    assert ok(admin.get(f"/platform/tenants/{t['id']}"))["seat_limit"] == 3

    ok(admin.put(f"/platform/plans/{code}", {**new, "version": 2, "is_active": False}))
    again = {**body, "slug": unique("co")}
    assert admin.post("/platform/tenants", again).json()["code"] == "unknown_plan"
    assert admin.put("/platform/plans/nothing", new).json()["code"] == "plan_not_found"
    # Those who have it keep it.
    sub = {"version": 1, "plan_code": code, "seat_limit": 4, "storage_mb": 50, "ai_monthly_tokens": 5}
    assert ok(admin.put(f"/platform/tenants/{t['id']}/subscription", sub))["seat_limit"] == 4


def test_a_price_needs_a_currency(admin):
    body = {"code": f"p{uuid4().hex[:8]}", "name": "Priced", **PLAN}
    assert admin.post("/platform/plans", {**body, "monthly_price": "10"}).status_code == 422
    assert ok(admin.post("/platform/plans", {**body, "monthly_price": "10", "currency": "KES"}), 201)


def test_subscription_refuses_an_unknown_plan(admin, a):
    assert patch(admin, a, plan_code="imaginary").json()["code"] == "unknown_plan"
    missing = {"version": 1, "plan_code": "starter", "seat_limit": 4, "storage_mb": 1, "ai_monthly_tokens": 5}
    assert admin.put(f"/platform/tenants/{uuid4()}/subscription", missing).status_code == 404


def test_the_organisation_sees_its_plan_and_use(admin):
    s = Books()
    ok(patch(admin, s.world, storage_mb=77))
    sub = ok(s.owner.get("/tenants/current/subscription"))
    assert (sub["storage_mb"], sub["seats_used"] > 1, sub["plan_name"]) == (77, True, "Starter")


# --- Parts that are switched off ---


def test_a_part_that_is_off_is_gone_for_everyone_at_once(admin):
    s, other = Books(), Books()
    assert s.books.get("/journal-entries").status_code == 200
    before = ok(s.owner.get("/auth/me"))["active_tenant"]["permissions"]
    ok(patch(admin, s.world, modules_off=["finance"]))
    for api in (s.books, s.owner):
        r = api.get("/journal-entries")
        assert (r.status_code, r.json()["code"]) == (403, "permission_denied")
    after = ok(s.owner.get("/auth/me"))["active_tenant"]["permissions"]
    assert "accounting:read" in before and "accounting:read" not in after and "sale:read" in after
    assert other.books.get("/journal-entries").status_code == 200
    # Nothing was lost
    ok(patch(admin, s.world, modules_off=[]))
    assert s.books.get("/journal-entries").status_code == 200


def test_payments_wait_while_connections_are_off(admin):
    s = Linked()
    c = s.connect()
    ok(patch(admin, s.world, modules_off=["connections"]))
    s.send(c, status=503)
    # Somebody without the secret learns nothing from that.
    s.send(c, status=401, secret="x" * 40)
    ok(patch(admin, s.world, modules_off=[]))
    s.send(c)


def test_incident_switches(admin, monkeypatch):
    s = Linked()
    c = s.connect()
    names = {x["name"] for x in ok(admin.get("/platform/switches"))}
    assert names == {"ai", "exports", "fiscal", "payments"}
    try:
        for name in ("payments", "exports"):
            ok(admin.post(f"/platform/switches/{name}", {"enabled": False, "reason": "Trouble there"}))
        s.send(c, status=503)
        body = {"with_files": False, "password": "Mvua-nyingi-2026"}
        assert s.owner.post("/leaving/exports", body).json()["code"] == "exports_off"
    finally:
        for name in ("payments", "exports"):
            ok(admin.post(f"/platform/switches/{name}", {"enabled": True, "reason": "Works again"}))
    s.send(c)


def test_fiscal_switch_holds_documents_back(admin):
    s = Linked()
    s.activate()
    order = s.confirmed("1")
    s.sent(order)
    invoice = s.bill(order)
    try:
        ok(admin.post("/platform/switches/fiscal", {"enabled": False, "reason": "Trouble there"}))
        assert s.submissions()[invoice["number"]]["status"] == "pending"
    finally:
        ok(admin.post("/platform/switches/fiscal", {"enabled": True, "reason": "Works again"}))
    with uow("worker") as db:
        db.execute(text("UPDATE outbox_events SET available_at = now() WHERE status = 'pending'"))
    assert s.submissions()[invoice["number"]]["status"] == "accepted"


# --- Charges ---


def charge(**extra):
    first = TODAY.replace(day=1)
    return {
        "description": "Use of TradeIntel", "period_from": first.isoformat(),
        "period_to": (first + timedelta(days=27)).isoformat(), "amount": "2500.00", "currency": "KES",
        "due_on": TODAY.isoformat(), **extra,
    }  # fmt: skip


def test_charges_are_entered_and_paid_by_hand(admin, a, b):
    url = f"/platform/tenants/{a.tenant_id}/charges"
    c = ok(admin.post(url, charge()), 201)
    assert c["number"].startswith(f"TI-{TODAY.year}-") and c["status"] == "open"
    r = admin.post(url, charge(period_from=charge()["period_to"], period_to=charge()["period_to"]))
    assert r.json()["code"] == "period_charged" and c["number"] in r.json()["detail"]
    ok(admin.post(f"/platform/tenants/{b.tenant_id}/charges", charge()), 201)
    assert admin.post(f"/platform/tenants/{uuid4()}/charges", charge()).status_code == 404

    late = {"paid_on": (TODAY + timedelta(days=3)).isoformat(), "reference": "TT1"}
    assert admin.post(f"/platform/charges/{c['id']}/paid", late).json()["code"] == "future_date"
    paid = ok(admin.post(f"/platform/charges/{c['id']}/paid", {**late, "paid_on": TODAY.isoformat()}))
    assert paid["status"] == "paid"
    assert admin.post(f"/platform/charges/{c['id']}/cancel", WHY).json()["code"] == "invalid_transition"

    mine = ok(a.owner().get("/tenants/current/charges"))
    assert [x["number"] for x in mine["items"]] == [c["number"]], "and none of another organisation"
    marketer = a.api(a.member("field_marketer"))
    assert marketer.get("/tenants/current/charges").status_code == 403


def test_a_cancelled_charge_makes_room(admin, a):
    url = f"/platform/tenants/{a.tenant_id}/charges"
    first = ok(admin.post(url, charge()), 201)
    ok(admin.post(f"/platform/charges/{first['id']}/cancel", WHY))
    second = ok(admin.post(url, charge()), 201)
    assert second["number"] > first["number"], "a number is never used again"
    assert admin.post(f"/platform/charges/{uuid4()}/cancel", WHY).status_code == 404


# --- Support access ---


def ask(admin, world, *areas, hours=4):
    body = {"areas": list(areas) or ["stock"], "hours": hours, "reason": "Ticket 12, wrong stock"}
    return ok(admin.post(f"/platform/tenants/{world.tenant_id}/support-access", body), 201)


def enter(admin, world, status=200):
    ok(admin.post("/auth/switch-tenant", {"tenant_id": str(world.tenant_id)}), status)
    return admin.me()


def test_support_needs_leave_and_only_looks(admin):
    s = Books()
    w = s.world
    row = ask(admin, w, "stock", "sales")
    enter(admin, w, 404)
    while relay_once(50):
        pass
    mail = mails(w.owner_email)[-1]
    assert "Nothing is visible until you allow it" in mail and "Ticket 12" not in mail
    assert admin.post(f"/platform/tenants/{w.tenant_id}/support-access", {
        "areas": ["stock"], "hours": 1, "reason": "Once more"}).json()["code"] == "already_requested"  # fmt: skip

    assert s.books.get("/support-access").status_code == 403
    assert ok(s.owner.get("/support-access"))["items"][0]["reason"] == "Ticket 12, wrong stock"
    url = f"/support-access/{row['id']}"
    assert s.owner.post(f"{url}/approve", {"areas": ["finance"]}).json()["code"] == "not_requested"
    ok(s.owner.post(f"{url}/approve", {"areas": ["stock"]}), 204)
    given = ok(s.owner.get("/support-access"))["items"][0]
    assert given["is_active"] and given["areas"] == ["stock"]

    me = enter(admin, w)
    assert me["active_tenant"]["is_support"] is True
    assert str(w.tenant_id) in [t["tenant_id"] for t in me["support_tenants"]]
    assert admin.get("/warehouses").status_code == 200
    for path in ("/sales-orders", "/accounts", "/memberships", "/audit-events", "/suppliers"):
        assert admin.get(path).status_code == 403, path
    # Looking only, also where the right alone would do
    r = admin.post("/warehouses", {"name": "New", "code": "NEW"})
    assert r.json()["code"] == "support_read_only"
    for path in (f"/photos/{uuid4()}", "/field-data", f"/documents/{uuid4()}/content"):
        assert admin.get(path).json()["code"] == "support_read_only", path
    assert admin.get("/leaving").json()["code"] == "not_a_member"
    assert (
        admin.post("/leaving/exports", {"with_files": True, "password": "Mvua-nyingi-2026"}).status_code
        == 403
    )

    seen = ok(s.owner.get("/audit-events", params={"action": "support.viewed"}))["items"]
    assert "/warehouses" in {e["target_id"] for e in seen}

    ok(s.owner.post(f"{url}/end"), 204)
    assert admin.get("/warehouses").json()["code"] == "not_a_member", "at once"
    enter(admin, w, 404)


def test_support_access_ends_by_itself(admin, a, b):
    row = ask(admin, a, "sales")
    ok(a.owner().post(f"/support-access/{row['id']}/approve", {}), 204)
    enter(admin, a)
    assert admin.get("/customers").status_code == 200
    enter(admin, b, 404)
    owner_sql("ALTER TABLE support_access NO FORCE ROW LEVEL SECURITY")
    try:
        owner_sql("UPDATE support_access SET expires_at = now() WHERE id = :i", i=row["id"])
    finally:
        owner_sql("ALTER TABLE support_access FORCE ROW LEVEL SECURITY")
    assert admin.get("/customers").json()["code"] == "not_a_member"
    ask(admin, a, "sales")  # And can be asked for again


def test_support_sees_no_contacts_and_no_exact_place(admin):
    """All areas, and every page that needs no ID."""
    s = Books()
    lab_customer = ok(
        s.owner.post(
            "/customers",
            {
                "name": unique("Shop"), "business_type": "retailer", "town": "Nairobi",
                "contacts": [{"name": "Wanjiku Siri", "phone": "+254711222333", "notice_given": True}],
                "location": {"latitude": "-1.28645", "longitude": "36.81725", "agreed": True},
            },
        ),
        201,
    )  # fmt: skip
    ok(
        s.owner.put(
            f"/suppliers/{s.vendor['id']}/contacts",
            {
                "contacts": [
                    {"name": "Chen Siri", "email": "chen.siri@factory.example", "phone": "+8613800000000"}
                ]
            },
        )
    )
    row = ask(admin, s.world, "people", "research", "purchasing", "stock", "sales", "finance")
    ok(s.owner.post(f"/support-access/{row['id']}/approve", {}), 204)
    enter(admin, s.world)
    secrets = ("Siri", "254711222333", "8613800000000", "1.28645", "36.81725")
    paths = [
        p for p, v in app.openapi()["paths"].items()
        if "get" in v and "{" not in p and "/platform/" not in p and "/auth/" not in p
    ] + [f"/api/v1/customers/{lab_customer['id']}", f"/api/v1/suppliers/{s.vendor['id']}",
         f"/api/v1/suppliers/{s.vendor['id']}/contacts"]  # fmt: skip
    opened = 0
    for path in paths:
        r = admin.get(path.removeprefix("/api/v1"))
        opened += r.status_code == 200
        assert not [x for x in secrets if x in r.text], path
    assert opened > 20


def test_refused_and_given_back(admin, a, b):
    row = ask(admin, a)
    assert b.owner().post(f"/support-access/{row['id']}/approve", {}).status_code == 404
    ok(a.owner().post(f"/support-access/{row['id']}/refuse"), 204)
    assert ok(a.owner().get("/support-access"))["items"][0]["status"] == "refused"
    assert a.owner().post(f"/support-access/{row['id']}/approve", {}).json()["code"] == "invalid_transition"
    enter(admin, a, 404)
    row = ask(admin, a)
    ok(admin.post(f"/platform/support-access/{row['id']}/give-back"), 204)
    assert admin.post(f"/platform/support-access/{row['id']}/give-back").status_code == 409


def test_a_member_who_is_platform_admin_cannot_let_themselves_in(admin):
    w = make_world()
    address, user_id = platform_admin()
    row = ask(admin, w)
    # The same person is also an administrator there. That is allowed, but not for deciding this.
    w.member("tenant_administrator", address=address)
    both = Api().login(address)
    ok(both.post("/auth/switch-tenant", {"tenant_id": str(w.tenant_id)}))
    both.me()
    assert both.post(f"/support-access/{row['id']}/approve", {}).json()["code"] == "self_approval"
    with uow("auth", tenant_id=w.tenant_id) as db:  # So that other tests start without a membership
        db.execute(text("UPDATE memberships SET status = 'removed' WHERE user_id = :u"), {"u": user_id})


def test_the_database_does_not_let_the_platform_approve(admin, a):
    row = ask(admin, a)
    for statement in (
        "UPDATE support_access SET status = 'approved' WHERE id = :i",
        "UPDATE support_access SET areas = '[\"finance\"]' WHERE id = :i",
        "UPDATE support_access SET expires_at = now() + interval '1 day' WHERE id = :i",
    ):
        with pytest.raises(DBAPIError), uow("platform") as db:
            db.execute(text(statement), {"i": row["id"]})


# --- Health and incidents ---


def test_health_and_a_failed_event(admin, a):
    ok(admin.get("/platform/health"))
    for name in ("worker", "slow_worker", "ai_worker"):
        celery_app.alive(name)
    with uow("app", tenant_id=a.tenant_id) as db:
        event = db.execute(
            text(
                "INSERT INTO outbox_events (id, tenant_id, event_type, payload) "
                "VALUES (gen_random_uuid(), :t, 'nobody.knows', '{}')"
            ),
            {"t": a.tenant_id},
        )
        assert event.rowcount == 1
    with uow("worker") as db:
        db.execute(
            text(
                "UPDATE outbox_events SET status = 'dead', last_error = 'KeyError' WHERE event_type = 'nobody.knows'"
            )
        )
    h = ok(admin.get("/platform/health"))
    late = {c["name"]: c["late"] for c in h["checks"]}
    assert late["worker"] is late["slow_worker"] is False
    assert late["backup"] is True, "a check that never happened is late"
    assert h["queue_dead"] >= 1 and h["redis_state"] and h["database_bytes"] > 0
    dead = [e for e in ok(admin.get("/platform/dead-events")) if e["event_type"] == "nobody.knows"]
    assert "payload" not in dead[0]
    ok(admin.post(f"/platform/dead-events/{dead[0]['id']}/retry"), 204)
    assert admin.post(f"/platform/dead-events/{dead[0]['id']}/retry").json()["code"] == "invalid_transition"
    assert admin.post(f"/platform/dead-events/{uuid4()}/retry").status_code == 404
    with uow("worker") as db:
        db.execute(text("DELETE FROM outbox_events WHERE event_type = 'nobody.knows'"))
    with uow("platform") as db:
        assert {c.name for c in health.checks(db)} == set(health.EXPECTED) - {"ai_worker"}, "off in tests"


def test_signing_everyone_out(admin, a, b):
    one, two = a.owner(), b.owner()
    ok(admin.post(f"/platform/tenants/{a.tenant_id}/end-sessions", {"reason": "Stolen telephone"}))
    assert one.get("/branches").status_code == 401 and two.get("/branches").status_code == 200
    ok(admin.post("/platform/end-all-sessions", {"reason": "Incident drill"}))
    assert two.get("/branches").status_code == 401
    assert admin.get("/platform/overview").status_code == 200, "who asks stays"
    seen = ok(a.owner().get("/audit-events", params={"action": "sessions.ended"}))["items"]
    assert seen[0]["reason"] == "Stolen telephone"


def test_announcements_reach_everyone_until_they_end(admin, a):
    text_ = f"Maintenance on Sunday {uuid4().hex[:6]}"
    row = ok(admin.post("/platform/announcements", {"severity": "warning", "message": text_}), 201)
    api = a.owner()
    assert text_ in [x["message"] for x in api.me()["announcements"]]
    ok(admin.post(f"/platform/announcements/{row['id']}/end"), 204)
    assert text_ not in [x["message"] for x in api.me()["announcements"]]
    assert api.post("/platform/announcements", {"severity": "info", "message": "Mine"}).status_code == 403


# --- What is refused ---


def test_unknown_things_are_not_found(admin):
    nobody = f"/platform/tenants/{uuid4()}"
    support = {"areas": ["stock"], "hours": 1, "reason": "Nobody there"}
    for path, body in (
        ("suspend", WHY),
        ("renew-owner-invitation", {"owner_email": "o@co.example"}),
        ("support-access", support),
        ("end-sessions", WHY),
    ):
        assert admin.post(f"{nobody}/{path}", body).status_code == 404, path
    assert admin.post(f"/platform/announcements/{uuid4()}/end").status_code == 404
    assert admin.post(f"/platform/support-access/{uuid4()}/give-back").status_code == 404
    assert admin.put(f"{nobody}/closure/hold", {"reason": "Nobody"}).status_code in (404, 409)


def test_an_inactive_organisation_is_left_alone(admin, a):
    base = f"/platform/tenants/{a.tenant_id}"
    ok(admin.post(f"{base}/suspend", WHY))
    support = {"areas": ["stock"], "hours": 1, "reason": "While suspended"}
    for path, body in (
        ("support-access", support),
        ("renew-owner-invitation", {"owner_email": "o@co.example"}),
    ):
        assert admin.post(f"{base}/{path}", body).status_code == 409, path


def test_messages_end_later_and_once(admin):
    body = {"severity": "info", "message": "Already over"}
    r = admin.post("/platform/announcements", {**body, "ends_at": "2020-01-01T00:00:00Z"})
    assert r.json()["code"] == "end_in_past"
    row = ok(admin.post("/platform/announcements", body), 201)
    ok(admin.post(f"/platform/announcements/{row['id']}/end"), 204)
    assert admin.post(f"/platform/announcements/{row['id']}/end").json()["code"] == "invalid_transition"


def test_only_what_is_open_can_be_ended(admin, a):
    row = ask(admin, a)
    owner = a.owner()
    assert owner.post(f"/support-access/{row['id']}/end").json()["code"] == "invalid_transition"
    ok(owner.post(f"/support-access/{row['id']}/approve", {}), 204)
    other = Api().login(platform_admin()[0])
    ok(owner.post(f"/support-access/{row['id']}/end"), 204)
    assert (
        other.post(f"/platform/support-access/{row['id']}/give-back").json()["code"] == "invalid_transition"
    )
    r = admin.put(f"/platform/tenants/{a.tenant_id}/closure/hold", {"reason": "Not leaving"})
    assert r.json()["code"] == "invalid_transition"


def test_support_needs_a_second_factor(admin, a):
    from app.cli import grant_platform_admin
    from tests.integration.helpers import PASSWORD

    address = f"{unique('pa')}@platform.example"
    user_id = grant_platform_admin(address, "No Mfa", PASSWORD)
    # Even if a request came about: asking already needs the second factor.
    engine = owner_engine()
    with engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.erase_tenant', :t, true)"), {"t": str(a.tenant_id)})
        conn.execute(
            text(
                "INSERT INTO support_access (id, tenant_id, user_id, user_name, reason, areas, hours, status, "
                "decided_by, expires_at) VALUES (gen_random_uuid(), :t, :u, 'No Mfa', 'Test', '[\"stock\"]', 1, "
                "'approved', :o, now() + interval '1 hour')"
            ),
            {"t": a.tenant_id, "u": user_id, "o": a.owner_id},
        )
    engine.dispose()
    api = Api().login(address)
    api.post("/auth/switch-tenant", {"tenant_id": str(a.tenant_id)})
    api.me()
    assert api.get("/warehouses").json()["code"] == "mfa_required"
