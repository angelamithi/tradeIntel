"""Branches, organisation settings, idempotency, audit reads, health and failure behaviour."""

import csv
import io
from concurrent.futures import ThreadPoolExecutor

import redis as redis_lib
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core import redis
from app.main import app
from tests.integration.helpers import Api, unique


def test_branch_lifecycle(a):
    api = a.owner()
    branch = api.post("/branches", {"code": "nbo", "name": "  Nairobi  ", "town": "Nairobi"}).json()
    assert (branch["code"], branch["name"], branch["version"]) == ("NBO", "Nairobi", 1)
    url = f"/branches/{branch['id']}"
    assert api.patch(url, {"town": None, "is_active": False, "version": 1}).json()["town"] is None
    assert api.patch(url, {"name": "Lost update", "version": 1}).json()["code"] == "stale_version"
    assert api.patch(url, {"name": None, "version": 2}).status_code == 422
    assert api.post("/branches", {"code": "NBO", "name": "Dup"}).json()["code"] == "duplicate_code"
    assert api.get("/branches", params={"include_inactive": False}).json()["items"] == []


def test_pagination_is_stable_while_rows_are_added(a):
    api = a.owner()
    for i in range(7):
        api.post("/branches", {"code": f"B{i}", "name": f"Branch {i}"})
    seen, cursor = [], None
    while True:
        page = api.get("/branches", params={"limit": 3, **({"cursor": cursor} if cursor else {})}).json()
        seen += [b["code"] for b in page["items"]]
        api.post("/branches", {"code": unique("N")[:12].upper(), "name": "Added meanwhile"})
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == [f"B{i}" for i in reversed(range(7))]
    assert api.get("/branches", params={"cursor": "junk"}).json()["code"] == "invalid_cursor"
    assert api.get("/branches", params={"limit": 1000}).status_code == 422


def test_organisation_settings(a):
    api = a.owner()
    r = api.patch("/tenants/current", {"name": "Renamed Ltd", "timezone": "Africa/Kampala", "version": 1})
    assert (r.json()["name"], r.json()["version"]) == ("Renamed Ltd", 2)
    assert api.patch("/tenants/current", {"name": "Again", "version": 1}).json()["code"] == "stale_version"
    assert api.patch("/tenants/current", {"timezone": "Mars/Base", "version": 2}).status_code == 422
    change = api.get("/audit-events", params={"action": "tenant.updated"}).json()["items"][0]["changes"]
    assert change["timezone"] == ["Africa/Nairobi", "Africa/Kampala"]


def test_idempotent_create(a):
    api = a.owner()
    key = {"Idempotency-Key": unique("key")}
    body = {"code": "NBO", "name": "Nairobi"}
    first = api.post("/branches", body, headers=key)
    again = api.post("/branches", body, headers=key)
    assert first.json() == again.json()
    assert "idempotency-replayed" not in first.headers and again.headers["idempotency-replayed"] == "true"
    other = api.post("/branches", {"code": "MSA", "name": "Mombasa"}, headers=key)
    assert other.json()["code"] == "idempotency_key_reused"


def test_idempotent_create_in_parallel(a):
    api = a.owner()
    key = {"Idempotency-Key": unique("key")}
    body = {"code": "NBO", "name": "Nairobi"}
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda _: api.post("/branches", body, headers=key), range(6)))
    assert {r.status_code for r in results} == {201}
    assert len({r.json()["id"] for r in results}) == 1


def test_idempotency_keys_are_private_to_the_tenant(a, b):
    key = {"Idempotency-Key": unique("key")}
    body = {"code": "NBO", "name": "Nairobi"}
    one = a.owner().post("/branches", body, headers=key)
    two = b.owner().post("/branches", body, headers=key)
    assert one.json()["id"] != two.json()["id"]


def test_failed_request_does_not_use_up_the_key(a):
    api = a.owner()
    key = {"Idempotency-Key": unique("key")}
    api.post("/branches", {"code": "NBO", "name": "Nairobi"})
    assert api.post("/branches", {"code": "NBO", "name": "Dup"}, headers=key).status_code == 409
    assert api.post("/branches", {"code": "KSM", "name": "Kisumu"}, headers=key).status_code == 201


def test_audit_export_is_safe_and_recorded(a):
    api = a.owner()
    member = a.membership_id(a.member("auditor"))
    formula = '=HYPERLINK("http://evil.example")'
    api.post(f"/memberships/{member}/suspend", {"reason": formula})
    r = api.get("/audit-events/export")
    assert r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert next(x for x in rows if x["action"] == "membership.suspended")["reason"] == "'" + formula
    assert api.get("/audit-events").json()["items"][0]["action"] == "audit.exported"


def test_health_and_metrics():
    http = TestClient(app)
    assert http.get("/health/live").json() == {"status": "ok"}
    assert http.get("/health/ready").json() == {"status": "ok"}
    Api().get("/no-such-route")
    metrics = http.get("/internal/metrics").text
    assert "ti_http_requests_total" in metrics and 'route="unmatched"' in metrics


# --- Fail closed ---


def test_redis_outage_refuses_requests(a, monkeypatch):
    api = a.owner()
    broken = redis_lib.Redis(port=1, socket_connect_timeout=0.1)
    monkeypatch.setattr(redis, "state", lambda: broken)
    r = api.get("/branches")
    assert (r.status_code, r.json()["code"]) == (503, "service_unavailable")
    assert Api().post("/auth/login", {"email": a.owner_email, "password": "x"}).status_code == 503
    ready = TestClient(app).get("/health/ready")
    assert (ready.status_code, ready.json()) == (503, {"status": "unavailable"})


def test_failed_commit_is_not_reported_as_success(a, monkeypatch):
    """The transaction must end before the response starts."""
    from sqlalchemy.orm import Session

    api = a.owner()

    def failing(self):
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    with monkeypatch.context() as m:
        m.setattr(Session, "commit", failing)
        r = api.post("/branches", {"code": "NBO", "name": "Nairobi"})
    assert r.status_code == 503
    assert api.get("/branches").json()["items"] == []


def test_rate_limit(a, monkeypatch):
    from app.core.config import get_settings

    api = a.owner()
    monkeypatch.setattr(get_settings(), "user_rate_limit_per_minute", 5)
    codes = [api.get("/branches").status_code for _ in range(10)]
    assert codes[-1] == 429
