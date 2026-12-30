import pytest
from sqlalchemy import text

from app.core.db import uow
from app.workers.outbox import relay_once
from tests.integration.helpers import (
    PASSWORD,
    Api,
    link_token,
    mails,
    owner_engine,
    platform_admin,
    unique,
)


@pytest.fixture
def admin():
    return Api().login(platform_admin()[0])


def test_provision_then_owner_accepts(admin):
    slug, owner = unique("co"), f"{unique('o')}@co.example"
    body = {"name": "Kilimo Test Ltd", "slug": slug, "owner_email": owner, "seat_limit": 5}
    created = admin.post("/platform/tenants", body)
    assert created.status_code == 201
    assert created.json()["status"] == "trial" and created.json()["seats_used"] == 0
    assert admin.post("/platform/tenants", body).json()["code"] == "duplicate_slug"
    while relay_once(50):
        pass
    accept = {"token": link_token(mails(owner)[0]), "full_name": "Owner", "password": PASSWORD}
    assert Api().post("/auth/invitations/accept", accept).status_code == 204
    me = Api().login(owner).me()
    assert me["tenant_blocked"] == "mfa_required", "a new owner must enrol before using the tenant"
    assert admin.get(f"/platform/tenants/{created.json()['id']}").json()["seats_used"] == 1


def test_tenant_owner_is_not_a_platform_admin(a):
    api = a.owner()
    assert api.me()["is_platform_admin"] is False
    for path in ("/platform/overview", "/platform/tenants", "/platform/audit-events"):
        assert api.get(path).json()["code"] == "not_platform_admin"


def test_platform_admin_has_no_tenant_access(admin, a):
    r = admin.post("/auth/switch-tenant", {"tenant_id": str(a.tenant_id)})
    assert r.status_code == 404
    assert admin.get("/memberships").json()["code"] == "no_active_tenant"


def test_platform_access_requires_mfa():
    address = f"{unique('pa')}@platform.example"
    from app.cli import grant_platform_admin

    grant_platform_admin(address, "No Mfa", PASSWORD)
    api = Api().login(address)
    assert api.get("/platform/overview").json()["code"] == "mfa_required"


def test_revoked_platform_admin_loses_access_immediately():
    from app.cli import grant_platform_admin
    from tests.integration.helpers import TOTP

    address = f"{unique('pa')}@platform.example"
    user_id = grant_platform_admin(address, "Short Lived", PASSWORD, TOTP)
    api = Api().login(address)
    assert api.get("/platform/overview").status_code == 200
    engine = owner_engine()
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM platform_admins WHERE user_id = :u"), {"u": user_id})
    engine.dispose()
    assert api.get("/platform/overview").status_code == 403


def test_lifecycle_is_audited_on_both_sides(admin, a):
    base = f"/platform/tenants/{a.tenant_id}"
    assert admin.post(f"{base}/suspend", {"reason": "Payment overdue"}).json()["status"] == "suspended"
    assert admin.post(f"{base}/suspend", {"reason": "Again"}).json()["code"] == "invalid_transition"
    assert admin.post(f"{base}/activate", {"reason": "Paid"}).json()["status"] == "active"
    mine = [
        e for e in admin.get("/platform/audit-events").json()["items"] if e["target_id"] == str(a.tenant_id)
    ]
    assert [e["action"] for e in mine] == ["tenant.active", "tenant.suspended", "tenant.provisioned"]
    seen = a.owner().get("/audit-events", params={"action": "tenant.suspended"}).json()["items"][0]
    assert seen["actor_type"] == "platform" and seen["reason"] == "Payment overdue"
    assert seen["actor_email"] is None, "staff addresses are not shown to tenants"


def test_closed_can_be_opened_again_until_it_is_erased(admin, a):
    base = f"/platform/tenants/{a.tenant_id}"
    assert admin.post(f"{base}/close", {"reason": "Contract ended"}).json()["closure_status"] == "closed"
    again = admin.post(f"{base}/activate", {"reason": "They came back"}).json()
    assert (again["status"], again["closure_status"]) == ("active", "withdrawn")


def test_subscription_limits(admin, a):
    url = f"/platform/tenants/{a.tenant_id}/subscription"
    body = {
        "version": 1, "plan_code": "starter", "seat_limit": 1, "storage_mb": 100, "ai_monthly_tokens": 5,
    }  # fmt: skip
    assert admin.put(url, body).json()["seat_limit"] == 1
    assert admin.put(url, body).json()["code"] == "stale_version"
    r = a.owner().post(
        "/invitations", {"email": f"{unique('x')}@a.example", "roles": [{"role_id": str(a.roles["auditor"])}]}
    )
    assert r.json()["code"] == "seat_limit_reached"


def test_provisioning_is_atomic(admin, monkeypatch):
    from app.domains.platform import service

    def boom(*_, **__):
        raise RuntimeError

    monkeypatch.setattr(service, "publish", boom)
    slug = unique("co")
    body = {"name": "Half Made", "slug": slug, "owner_email": "x@co.example"}
    r = admin.post("/platform/tenants", body)
    assert r.status_code == 500 and r.json()["code"] == "internal_error"
    with uow("platform") as db:
        assert db.execute(text("SELECT count(*) FROM tenants WHERE slug = :s"), {"s": slug}).scalar() == 0


def test_search_and_filter(admin, a):
    items = admin.get("/platform/tenants", params={"q": a.slug, "status": "active"}).json()["items"]
    assert [i["slug"] for i in items] == [a.slug]
    assert admin.get("/platform/tenants", params={"q": "%"}).json()["items"] == []
