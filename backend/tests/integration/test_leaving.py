"""Phase 8: a copy of everything, closing, erasing, and requests of people about their data."""

import hashlib
import io
import json
import zipfile
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app import cli
from app.core.config import get_settings
from app.core.db import Base, uow
from app.domains.leaving import erase as erasing
from app.domains.leaving import export
from app.domains.leaving.service import close_due, tidy_exports
from app.domains.privacy.requests import DAYS
from app.domains.privacy.service import apply_retention
from app.workers import handlers
from app.workers.outbox import relay_once
from tests.integration.helpers import PASSWORD, Api, mails, owner_engine, platform_admin, unique
from tests.integration.test_accounting import Books
from tests.integration.test_documents import jpeg, upload
from tests.integration.test_purchasing import TODAY, WHY
from tests.integration.test_saas import ask, ok


@pytest.fixture
def admin():
    return Api().login(platform_admin()[0])


@pytest.fixture
def slow(monkeypatch):
    """The queue `slow` works at once."""

    def send(_, args, queue):
        assert queue == "slow"
        export.run(UUID(args[0]), UUID(args[1]))

    monkeypatch.setattr(handlers.current_app, "send_task", lambda name, args, queue: send(name, args, queue))


def work():
    while relay_once(50):
        pass


def busy():
    """An organisation with something in many tables."""
    s = Books(tax=True)
    s.terms()
    order = s.confirmed("10")
    delivery = s.sent(order)
    s.bill(order)
    s.paid(500)
    s.back(delivery, 1)
    s.spend()
    s.post()
    contact = {"name": "Mama Siri", "phone": "0722000111", "notice_given": True}
    body = {"name": "=1+1", "business_type": "retailer", "town": "Nakuru", "contacts": [contact]}
    s.person = ok(s.owner.post("/customers", body), 201)
    s.file = upload(s, "supplier", s.vendor["id"], jpeg())
    return s


def take(s, status=202, **extra):
    return ok(s.owner.post("/leaving/exports", {"with_files": True, "password": PASSWORD, **extra}), status)


def counts(tenant_id):
    """{table: rows of this organisation}, looked up without row-level security."""
    engine = owner_engine()
    out = {}
    with engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.erase_tenant', :t, true)"), {"t": str(tenant_id)})
        for name, table in Base.metadata.tables.items():
            if "tenant_id" in table.c:
                n = conn.execute(
                    text(f"SELECT count(*) FROM {name} WHERE tenant_id = :t"),
                    {"t": tenant_id},
                ).scalar_one()
                if n:
                    out[name] = n
    engine.dispose()
    return out


def as_owner(tenant_id, statement, **values):
    engine = owner_engine()
    with engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.erase_tenant', :t, true)"), {"t": str(tenant_id)})
        conn.execute(text(statement), {"t": tenant_id, **values})
    engine.dispose()


# --- The copy ---


def test_the_copy_holds_everything_and_nothing_of_others(slow):
    s, other = busy(), busy()
    row = take(s)
    assert row["status"] == "queued"
    held = counts(s.world.tenant_id)
    work()
    done = ok(s.owner.get("/leaving/exports"))[0]
    assert done["status"] == "ready", done
    r = s.owner.get(f"/leaving/exports/{done['id']}/content")
    assert r.status_code == 200 and hashlib.sha256(r.content).hexdigest() == done["sha256"]
    assert int(r.headers["content-length"]) == len(r.content) == done["byte_size"]
    archive = zipfile.ZipFile(io.BytesIO(r.content))
    assert archive.testzip() is None
    manifest = json.loads(archive.read("manifest.json"))

    in_copy = {n[5:-6] for n in archive.namelist() if n.startswith("data/")}
    every = {n for n, t in Base.metadata.tables.items() if "tenant_id" in t.c}
    assert every - in_copy == set(export.LEFT_OUT), "every table, or a reason why not"
    changing = {"audit_events", "usage_counters"}
    for name, n in held.items():
        if name not in export.LEFT_OUT and name not in changing:
            assert manifest[f"data/{name}.jsonl"]["records"] == n, name
            lines = archive.read(f"data/{name}.jsonl")
            assert hashlib.sha256(lines).hexdigest() == manifest[f"data/{name}.jsonl"]["sha256"]
    assert len(held) > 40, "otherwise this test looks at little"

    everything = b"".join(archive.read(n) for n in archive.namelist())
    assert str(other.world.tenant_id).encode() not in everything
    assert other.world.owner_email.encode() not in everything
    assert s.world.owner_email.encode() in everything
    assert b"password_hash" not in everything and b"token_hash" not in everything
    assert archive.read(f"documents/{s.file['id']}.jpg")[:2] == b"\xff\xd8"
    # A name that a spreadsheet would run
    table = archive.read("tables/customers.csv").decode("utf-8-sig")
    assert "'=1+1" in table and ",=1+1" not in table
    assert "The copy of" in mails(s.world.owner_email)[-1]

    # Nobody else gets it
    assert other.owner.get(f"/leaving/exports/{done['id']}/content").status_code == 404
    assert s.books.get("/leaving/exports").status_code == 403
    actions = [e["action"] for e in ok(s.owner.get("/audit-events"))["items"]]
    assert {"tenant_export.requested", "tenant_export.ready", "tenant_export.downloaded"} <= set(actions)


def test_limits_of_the_copy(slow, monkeypatch):
    s = Books()
    assert s.owner.post("/leaving/exports", {"with_files": True, "password": "wrong-password-1"}).status_code in (
        401, 403, 422,
    )  # fmt: skip
    take(s, with_files=False)
    assert s.owner.post("/leaving/exports", {"password": PASSWORD}).json()["code"] == "export_running"
    monkeypatch.setattr(get_settings(), "export_max_bytes", 2000)
    work()
    failed = ok(s.owner.get("/leaving/exports"))[0]
    assert (failed["status"], failed["problem"]) == ("failed", "too_large")
    assert "export_chunks" not in counts(s.world.tenant_id)
    r = s.owner.get(f"/leaving/exports/{failed['id']}/content")
    assert r.json()["code"] == "export_not_available"
    monkeypatch.undo()
    monkeypatch.setattr(
        handlers.current_app, "send_task", lambda _, args, queue: export.run(UUID(args[0]), UUID(args[1]))
    )
    for _ in "ab":
        take(s, with_files=False)
        work()
    assert s.owner.post("/leaving/exports", {"password": PASSWORD}).json()["code"] == "too_many_exports"


def test_a_copy_is_made_once_and_goes_after_a_week(slow):
    s = Books()
    row = take(s, with_files=False)
    work()
    before = ok(s.owner.get("/leaving/exports"))[0]
    export.run(s.world.tenant_id, UUID(row["id"]))  # Delivered twice
    assert ok(s.owner.get("/leaving/exports"))[0] == before
    as_owner(s.world.tenant_id, "UPDATE tenant_exports SET expires_at = now() WHERE tenant_id = :t")
    assert s.owner.get(f"/leaving/exports/{row['id']}/content").status_code == 409
    with uow("app", tenant_id=s.world.tenant_id) as db:
        tidy_exports(db, s.world.tenant_id)
    assert ok(s.owner.get("/leaving/exports"))[0]["status"] == "removed"
    assert "export_chunks" not in counts(s.world.tenant_id)
    # A worker that died does not block the next copy.
    take(s, with_files=False)
    as_owner(
        s.world.tenant_id,
        "UPDATE tenant_exports SET created_at = now() - interval '4 hours', status = 'running' "
        "WHERE tenant_id = :t AND status = 'queued'",
    )
    with uow("app", tenant_id=s.world.tenant_id) as db:
        tidy_exports(db, s.world.tenant_id)
    assert {e["status"] for e in ok(s.owner.get("/leaving/exports"))} == {"removed", "failed"}


# --- Closing ---


def close(s, status=204, api=None, **extra):
    body = {"name": f"tenant {s.world.slug}", "password": PASSWORD, **WHY, **extra}
    return ok((api or s.owner).post("/leaving/close", body), status)


def test_closing_waits_and_can_be_withdrawn():
    s = Books()
    assert close(s, 422, name="Another one")["code"] == "name_differs"
    close(s, 403, api=s.world.api(s.world.member("tenant_administrator")))
    close(s)
    assert close(s, 409)["code"] == "closing_requested"
    state = ok(s.owner.get("/leaving"))
    assert state["closure"]["status"] == "requested" and state["status"] == "active"
    work()
    assert "asked to close" in mails(s.world.owner_email)[-1]
    with uow("platform") as db:
        close_due(db)
    assert s.owner.get("/branches").status_code == 200, "not before the day"
    ok(s.owner.post("/leaving/withdraw"), 204)
    assert s.owner.post("/leaving/withdraw").json()["code"] == "invalid_transition"
    as_owner(
        s.world.tenant_id, "UPDATE closures SET closes_at = now() - interval '1 day' WHERE tenant_id = :t"
    )
    with uow("platform") as db:
        close_due(db)
    assert s.owner.get("/branches").status_code == 200


def due(s):
    close(s)
    as_owner(s.world.tenant_id, "UPDATE closures SET closes_at = now() WHERE tenant_id = :t")
    with uow("platform") as db:
        assert close_due(db) >= 1


def test_after_closing_only_the_way_out_is_open(slow):
    s = busy()
    due(s)
    me = s.owner.me()
    assert me["tenant_blocked"] == "tenant_closed" and me["can_leave"] is True
    assert s.owner.get("/customers").json()["code"] == "tenant_closed"
    assert s.books.me()["can_leave"] is False
    assert s.books.get("/leaving").status_code == 403
    state = ok(s.owner.get("/leaving"))
    assert state["can_export"] is True and state["can_close"] is False
    take(s)
    work()
    row = ok(s.owner.get("/leaving/exports"))[0]
    assert row["status"] == "ready"
    assert s.owner.get(f"/leaving/exports/{row['id']}/content").status_code == 200
    assert close(s, 409)["code"] == "invalid_transition"


def test_suspended_can_take_its_records(slow, admin):
    s = Books()
    ok(admin.post(f"/platform/tenants/{s.world.tenant_id}/suspend", {"reason": "Unpaid charge"}))
    take(s, with_files=False)
    work()
    assert ok(s.owner.get("/leaving/exports"))[0]["status"] == "ready"
    s.owner.http.cookies.clear()
    again = Api().login(s.world.owner_email)
    ok(again.post("/auth/switch-tenant", {"tenant_id": str(s.world.tenant_id)}))
    assert again.me()["can_leave"] is True and again.get("/branches").status_code == 403


def test_an_organisation_cannot_close_itself_in_the_database():
    s = Books()
    close(s)
    for statement in (
        "UPDATE closures SET status = 'closed'",
        "UPDATE closures SET hold_reason = NULL",
        "DELETE FROM closures",
    ):
        with (
            pytest.raises(Exception, match=r"denied|violates"),
            uow("app", tenant_id=s.world.tenant_id) as db,
        ):
            db.execute(text(statement))


# --- Erasing ---


def past(s):
    as_owner(s.world.tenant_id, "UPDATE closures SET erase_after = now() WHERE tenant_id = :t")


def test_erasing_leaves_nothing_and_touches_nobody_else(admin):
    s, other = busy(), busy()
    ask(admin, s.world)
    ok(s.owner.post("/privacy/requests", request()), 201)
    ok(s.owner.post("/privacy/notices", NOTICE), 201)
    # Works in both
    shared = f"{unique('both')}@people.example"
    s.world.member("auditor", address=shared)
    other.world.member("auditor", address=shared)
    leaver = s.world.member("auditor")
    ok(admin.post(f"/platform/tenants/{s.world.tenant_id}/charges", {
        "description": "Use", "period_from": TODAY.isoformat(), "period_to": TODAY.isoformat(),
        "amount": "10", "currency": "KES", "due_on": TODAY.isoformat()}), 201)  # fmt: skip
    work()
    theirs = counts(other.world.tenant_id)

    for step, reason in ((None, "not closed"), (due, "still kept")):
        if step:
            step(s)
        with pytest.raises(erasing.NotAllowed, match=reason):
            cli.erase_tenant(s.world.slug)
    ok(admin.put(f"/platform/tenants/{s.world.tenant_id}/closure/hold", {"reason": "Tax inspection"}))
    past(s)
    with pytest.raises(erasing.NotAllowed, match="Tax inspection"):
        cli.erase_tenant(s.world.slug)
    ok(admin.put(f"/platform/tenants/{s.world.tenant_id}/closure/hold", {"reason": None}))

    done = cli.erase_tenant(s.world.slug)
    assert done["customers"] >= 1 and done["journal_entries"] >= 1 and done["audit_events"] > 10
    assert set(counts(s.world.tenant_id)) == erasing.KEPT, "our own papers about it"
    assert counts(other.world.tenant_id) == theirs

    assert Api().post("/auth/login", {"email": leaver, "password": PASSWORD}).status_code == 401
    assert Api().login(shared).me()["memberships"][0]["tenant_id"] == str(other.world.tenant_id)
    t = ok(admin.get(f"/platform/tenants/{s.world.tenant_id}"))
    assert t["name"] == "Erased organisation" and t["contact_email"] == "" and t["closure_status"] == "erased"
    assert s.world.slug not in t["slug"]
    r = admin.post(f"/platform/tenants/{s.world.tenant_id}/activate", {"reason": "Oops"})
    assert r.json()["code"] == "erased"
    with pytest.raises(erasing.NotAllowed, match="No such"):
        cli.erase_tenant(s.world.slug)
    # The trail of the platform says that it happened.
    events = ok(admin.get("/platform/audit-events"))["items"]
    assert events[0]["action"] == "tenant.erased" and events[0]["target_id"] == s.world.slug


def test_the_running_software_cannot_erase():
    s = busy()
    for role in ("app", "platform", "worker", "auth"):
        for statement in ("DELETE FROM journal_entries", "DELETE FROM audit_events", "DELETE FROM invoices"):
            with pytest.raises(Exception, match="denied"), uow(role, tenant_id=s.world.tenant_id) as db:
                db.execute(
                    text("SELECT set_config('app.erase_tenant', :t, true)"), {"t": str(s.world.tenant_id)}
                )
                db.execute(text(statement))


# --- Requests of people ---

NOTICE = {
    "language": "en",
    "text": "We write down your name and number to call you about our cloths. Ask us to remove it.",
}


def request(**extra):
    return {
        "kind": "access", "person": "Mama Siri", "contact": "0722000111", "received_on": TODAY.isoformat(), **extra
    }  # fmt: skip


def test_a_request_has_a_day_and_an_end():
    s = Books()
    for kind, days in DAYS.items():
        r = ok(s.owner.post("/privacy/requests", request(kind=kind)), 201)
        assert r["due_on"] == (TODAY + timedelta(days=days)).isoformat() and r["is_late"] is False
    late = ok(
        s.owner.post("/privacy/requests", request(received_on=(TODAY - timedelta(days=9)).isoformat())), 201
    )
    assert late["is_late"] is True
    tomorrow = (TODAY + timedelta(days=2)).isoformat()
    assert s.owner.post("/privacy/requests", request(received_on=tomorrow)).json()["code"] == "future_date"
    foreign = {**request(), "customer_id": str(uuid4())}
    assert s.owner.post("/privacy/requests", foreign).status_code == 404

    url = f"/privacy/requests/{late['id']}/close"
    assert s.owner.post(url, {"done": True, "outcome": "Copy given"}).status_code == 422, "who was it?"
    done = ok(
        s.owner.post(url, {"done": True, "identity_note": "Called the number", "outcome": "Copy given"})
    )
    assert done["status"] == "done" and done["is_late"] is False
    assert s.owner.post(url, {"done": False, "outcome": "Again"}).json()["code"] == "invalid_transition"
    waiting = ok(s.owner.get("/privacy/requests", params={"open_only": True}))["items"]
    assert len(waiting) == len(DAYS) and late["id"] not in {r["id"] for r in waiting}
    assert Books().owner.post(url, {"done": False, "outcome": "Not mine"}).status_code == 404
    assert s.books.get("/privacy/requests").status_code == 403


def test_old_requests_lose_the_person():
    s = Books()
    old, new = (ok(s.owner.post("/privacy/requests", request()), 201) for _ in "ab")
    for r in (old, new):
        body = {"done": True, "identity_note": "Known in person", "outcome": "Copy given"}
        ok(s.owner.post(f"/privacy/requests/{r['id']}/close", body))
    as_owner(
        s.world.tenant_id,
        "UPDATE privacy_requests SET closed_at = now() - interval '366 days' WHERE tenant_id = :t AND id = :i",
        i=old["id"],
    )
    with uow("app", tenant_id=s.world.tenant_id) as db:
        assert apply_retention(db, s.world.tenant_id).requests == 1
    rows = {r["id"]: r for r in ok(s.owner.get("/privacy/requests"))["items"]}
    assert (rows[old["id"]]["person"], rows[old["id"]]["contact"]) == (None, None)
    assert rows[old["id"]]["number"] and rows[new["id"]]["person"] == "Mama Siri"


def test_finding_a_person_and_giving_a_copy():
    s, other = busy(), busy()
    found = ok(s.owner.post("/privacy/find", {"text": "siri"}))
    assert [(f["where"], f["id"]) for f in found] == [("customer_contact", s.person["id"])]
    by_number = ok(s.owner.post("/privacy/find", {"text": "0722 000 111"}))
    assert [f["id"] for f in by_number] == [s.person["id"]], "however the number was written"
    assert ok(s.owner.post("/privacy/find", {"text": "100%_"})) == []
    copy = ok(s.owner.post(f"/privacy/customers/{s.person['id']}/copy"))
    assert copy["people"][0]["name"] == "Mama Siri" and copy["business"]["town"] == "Nakuru"
    assert s.owner.post(f"/privacy/customers/{other.person['id']}/copy").status_code == 404
    # Neither the words nor the name are in the trail, but that it was done is.
    trail = ok(s.owner.get("/audit-events"))
    assert {"privacy.searched", "privacy.copy_made"} <= {e["action"] for e in trail["items"]}
    assert "iri" not in json.dumps(
        [e["changes"] for e in trail["items"] if e["action"].startswith("privacy.")]
    )


def test_notices_are_kept_in_versions_and_reach_the_field():
    s = Books()
    marketer = s.world.api(s.world.member("field_marketer"))
    assert marketer.post("/privacy/notices", NOTICE).status_code == 403
    ok(s.owner.post("/privacy/notices", NOTICE), 201)
    ok(
        s.owner.post(
            "/privacy/notices",
            {"language": "sw", "text": "Tunaandika jina na namba yako ili tukupigie kuhusu vitambaa."},
        ),
        201,
    )
    now = ok(s.owner.post("/privacy/notices", {**NOTICE, "text": NOTICE["text"] + " Second version."}), 201)
    assert [(n["language"], n["version"]) for n in now] == [("en", 2), ("sw", 1)]
    offline = ok(marketer.get("/field-data"))["notices"]
    assert [n["language"] for n in offline] == ["en", "sw"] and offline[0]["text"].endswith("Second version.")
    assert len(ok(marketer.get("/privacy/notices"))) == 2


def test_the_record_of_processing():
    s = Books()
    entry = {
        "name": "Visits to shops", "purpose": "To learn what shops buy", "basis": "legitimate_interests",
        "people": "Owners of shops", "data": "Name, role, telephone", "kept_for": "12 months",
    }  # fmt: skip
    rows = ok(s.owner.post("/privacy/processing", entry), 201)
    assert (
        s.owner.post("/privacy/processing", {**entry, "name": "VISITS to shops"}).json()["code"]
        == "name_taken"
    )
    url = f"/privacy/processing/{rows[0]['id']}"
    changed = ok(s.owner.put(url, {**entry, "version": 1, "is_active": False}))
    assert (changed[0]["is_active"], changed[0]["version"]) == (False, 2)
    assert s.owner.put(url, {**entry, "version": 1}).json()["code"] == "stale_version"
    other = ok(s.owner.post("/privacy/processing", {**entry, "name": "Payroll"}), 201)
    second = next(r for r in other if r["name"] == "Payroll")
    r = s.owner.put(f"/privacy/processing/{second['id']}", {**entry, "version": 1})
    assert r.json()["code"] == "name_taken"
    assert s.owner.put(f"/privacy/processing/{uuid4()}", {**entry, "version": 1}).status_code == 404
    assert (
        s.owner.post("/privacy/processing", {**entry, "name": "x y", "basis": "because"}).status_code == 422
    )
