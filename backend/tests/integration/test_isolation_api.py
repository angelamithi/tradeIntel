"""Tenant A must not reach tenant B through any API path."""

from uuid import uuid4

import pytest

from app.core import redis
from tests.conftest import admin
from tests.integration.helpers import unique


@pytest.fixture
def b_ids(b):
    api = b.owner()
    branch = api.post("/branches", {"code": "NBO", "name": "Secret depot"}).json()
    role = api.post("/roles", {"name": "Custom", "permissions": ["branch:read_all"]}).json()
    invitation = api.post(
        "/invitations", {"email": f"{unique('x')}@b.example", "roles": [{"role_id": role["id"]}]}
    ).json()
    member = b.membership_id(b.member("accountant"))
    return {"branch": branch["id"], "role": role["id"], "invitation": invitation["id"], "member": str(member)}


def test_foreign_ids_look_like_missing_ones(a, b_ids):
    api = a.owner()
    reason = {"reason": "testing isolation"}
    role = {"name": "Stolen", "permissions": [], "version": 1}

    def attempts(ids):
        return [
            api.patch(f"/branches/{ids['branch']}", {"name": "Hacked", "version": 1}),
            api.get(f"/memberships/{ids['member']}"),
            api.put(f"/memberships/{ids['member']}/roles", {"roles": [{"role_id": str(a.roles["auditor"])}]}),
            api.post(f"/memberships/{ids['member']}/suspend", reason),
            api.post(f"/memberships/{ids['member']}/remove", reason),
            api.put(f"/roles/{ids['role']}", role),
            api.request("DELETE", f"/roles/{ids['role']}"),
            api.post(f"/invitations/{ids['invitation']}/resend"),
            api.post(f"/invitations/{ids['invitation']}/revoke"),
        ]

    foreign = attempts(b_ids)
    missing = attempts({k: str(uuid4()) for k in b_ids})
    assert [r.status_code for r in foreign] == [404] * len(foreign)
    assert [r.json()["detail"] for r in foreign] == [r.json()["detail"] for r in missing]


def test_foreign_role_and_branch_cannot_be_assigned(a, b_ids):
    api = a.owner()
    for role in (
        {"role_id": b_ids["role"]},
        {"role_id": str(a.roles["field_marketer"]), "scope_type": "branch", "branch_id": b_ids["branch"]},
    ):
        r = api.post("/invitations", {"email": f"{unique('x')}@a.example", "roles": [role]})
        assert r.json()["code"] == "unknown_role_or_branch"


def test_lists_search_and_export_show_only_own_data(a, b, b_ids):
    api = a.owner()
    for path in (
        "/branches",
        "/memberships",
        "/roles",
        "/invitations",
        "/audit-events",
        "/audit-events/export",
    ):
        text = api.get(path).text
        assert b.slug not in text and str(b.tenant_id) not in text
        assert not any(i in text for i in b_ids.values()), path
    assert api.get("/memberships", params={"q": b.slug}).json()["items"] == []
    foreign_actor = api.get("/audit-events", params={"actor_user_id": str(b.owner_id)})
    assert foreign_actor.json()["items"] == []


def test_foreign_cursor_leaks_nothing(a, b):
    for i in range(3):
        b.owner().post("/branches", {"code": f"B{i}", "name": "Secret depot"})
    cursor = b.owner().get("/branches", params={"limit": 1}).json()["next_cursor"]
    a.owner().post("/branches", {"code": "NBO", "name": "Own"})
    items = a.owner().get("/branches", params={"cursor": cursor}).json()["items"]
    assert all(i["name"] == "Own" for i in items)


def test_cannot_switch_to_foreign_tenant(a, b):
    api = a.owner()
    foreign = api.post("/auth/switch-tenant", {"tenant_id": str(b.tenant_id)})
    missing = api.post("/auth/switch-tenant", {"tenant_id": str(uuid4())})
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["detail"] == missing.json()["detail"]
    assert api.me()["active_tenant"]["id"] == str(a.tenant_id)


def test_client_supplied_tenant_is_ignored(a, b):
    api = a.owner()
    r = api.get(
        "/tenants/current", params={"tenant_id": str(b.tenant_id)}, headers={"X-Tenant-ID": str(b.tenant_id)}
    )
    assert r.json()["id"] == str(a.tenant_id)
    created = api.post("/branches", {"code": "NBO", "name": "Mine", "tenant_id": str(b.tenant_id)})
    assert created.status_code == 201
    assert b.owner().get("/branches").json()["items"] == []


def test_switching_changes_data_and_rights(a, b):
    shared = a.member("auditor")
    b.member("field_marketer", address=shared)
    api = a.api(shared)
    assert api.me()["tenant_blocked"] == "no_active_tenant"
    old_cookie = None
    for world, audit_status in ((a, 200), (b, 403)):
        assert api.post("/auth/switch-tenant", {"tenant_id": str(world.tenant_id)}).status_code == 200
        assert api.me()["active_tenant"]["id"] == str(world.tenant_id)
        assert api.get("/audit-events").status_code == audit_status
        if old_cookie:
            stale = api.http.__class__(api.http.app).get(
                "/api/v1/audit-events", headers={"Cookie": f"ti_access={old_cookie}"}
            )
            assert stale.status_code == 401, "tokens for the previous tenant must stop working"
        old_cookie = api.http.cookies["ti_access"]


def test_same_names_in_both_tenants(a, b):
    for world in (a, b):
        r = world.owner().post("/branches", {"code": "NBO", "name": "Nairobi"})
        assert r.status_code == 201


def test_poisoned_cache_key_of_other_tenant_is_not_used(a, b):
    """Rights cached for a user in one tenant must not apply in another."""
    shared = a.member("tenant_administrator")
    b.member("field_marketer", address=shared)
    api = a.api(shared)
    api.post("/auth/switch-tenant", {"tenant_id": str(a.tenant_id)})
    api.me()
    assert api.get("/roles").status_code == 200
    keys = admin(redis.cache()).keys("tenant:*")
    assert any(str(a.tenant_id) in k for k in keys)
    api.post("/auth/switch-tenant", {"tenant_id": str(b.tenant_id)})
    api.me()
    assert api.get("/roles").status_code == 403


@pytest.mark.parametrize("status", ["suspended", "closed"])
def test_inactive_tenant_is_blocked(a, status):
    from tests.integration.helpers import Api, platform_admin

    api = a.owner()
    admin = Api().login(platform_admin()[0])
    command = "suspend" if status == "suspended" else "close"
    r = admin.post(f"/platform/tenants/{a.tenant_id}/{command}", {"reason": "Unpaid invoice"})
    assert r.json()["status"] == status
    assert api.get("/branches").json()["code"] == f"tenant_{status}"
    assert api.me()["tenant_blocked"] == f"tenant_{status}"
    # Entering is possible, because an owner may still take the records away. Nothing else opens.
    assert api.post("/auth/switch-tenant", {"tenant_id": str(a.tenant_id)}).status_code == 200
    assert api.get("/branches").json()["code"] == f"tenant_{status}"


def test_tab_showing_another_tenant_is_stopped(a, b):
    """The header only asserts. It must never select a tenant."""
    api = a.owner()
    body = {"code": "NBO", "name": "Nairobi"}
    r = api.post("/branches", body, headers={"X-Expected-Tenant": str(b.tenant_id)})
    assert (r.status_code, r.json()["code"]) == (409, "tenant_changed")
    r = api.post("/branches", body, headers={"X-Expected-Tenant": str(a.tenant_id)})
    assert r.status_code == 201


def test_each_organisation_chooses_how_stock_is_costed(a, b):
    owner, url = a.owner(), "/tenants/current"
    tenant = owner.get(url).json()
    assert tenant["stock_costing"] == "fifo"
    body = {"stock_costing": "weighted_average", "version": tenant["version"]}
    assert a.api(a.member("field_marketer")).patch(url, body).status_code == 403
    assert owner.patch(url, {**body, "stock_costing": "lifo"}).status_code == 422
    assert owner.patch(url, body).json()["stock_costing"] == "weighted_average"
    assert b.owner().get(url).json()["stock_costing"] == "fifo"
    changes = [
        e["changes"] for e in owner.get("/audit-events").json()["items"] if e["action"] == "tenant.updated"
    ]
    assert changes == [{"stock_costing": ["fifo", "weighted_average"]}]
