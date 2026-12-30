import pytest

from tests.integration.helpers import unique

REASON = {"reason": "Left the company"}


def assign(role_id, branch=None):
    scope = {"scope_type": "branch", "branch_id": str(branch)} if branch else {}
    return {"roles": [{"role_id": str(role_id), **scope}]}


def custom(api, *permissions):
    r = api.post("/roles", {"name": unique("Role"), "permissions": list(permissions)})
    assert r.status_code == 201, r.text
    return r.json()


def test_cannot_create_role_beyond_own_rights(a):
    limited = custom(a.owner(), "role:manage", "role:read_all")
    api = a.api(a.member(limited["id"]))
    body = {"name": "Sneaky", "permissions": ["role:manage", "membership:manage"]}
    assert api.post("/roles", body).json()["code"] == "exceeds_own_permissions"
    assert api.post("/roles", {**body, "permissions": ["role:read_all"]}).status_code == 201


def test_cannot_change_role_stronger_than_self(a):
    owner = a.owner()
    strong = custom(owner, "membership:manage", "role:read_all")
    limited = custom(owner, "role:manage", "role:read_all")
    api = a.api(a.member(limited["id"]))
    weaker = {"name": "Weaker", "permissions": [], "version": 1}
    assert api.put(f"/roles/{strong['id']}", weaker).json()["code"] == "exceeds_own_permissions"
    assert api.request("DELETE", f"/roles/{strong['id']}").json()["code"] == "exceeds_own_permissions"


def test_cannot_assign_or_invite_beyond_own_rights(a):
    limited = custom(a.owner(), "role:assign", "invitation:create", "membership:read_all", "branch:read_all",
                     "tenant:read_own", "catalogue:read_all", "purchase:receive", "shipment:read_all",
                     "stock:read_all", "stock:move", "stock:adjust", "delivery:manage")  # fmt: skip
    api = a.api(a.member(limited["id"]))
    target = a.membership_id(a.member("warehouse_attendant"))
    admin_role = a.roles["tenant_administrator"]
    r = api.put(f"/memberships/{target}/roles", assign(admin_role))
    assert r.json()["code"] == "exceeds_own_permissions"
    r = api.post("/invitations", {"email": f"{unique('x')}@a.example", **assign(admin_role)})
    assert r.json()["code"] == "exceeds_own_permissions"
    assert api.put(f"/memberships/{target}/roles", assign(a.roles["warehouse_attendant"])).status_code == 200


def test_administrator_cannot_create_or_touch_an_owner(a):
    api = a.api(a.member("tenant_administrator"))
    target = a.membership_id(a.member("field_marketer"))
    owner = a.membership_id(a.owner_email)
    owner_role = a.roles["tenant_owner"]
    assert api.put(f"/memberships/{target}/roles", assign(owner_role)).status_code == 403
    assert (
        api.post("/invitations", {"email": f"{unique('x')}@a.example", **assign(owner_role)}).status_code
        == 403
    )
    for command in ("suspend", "remove"):
        assert api.post(f"/memberships/{owner}/{command}", REASON).status_code == 403
    assert api.put(f"/memberships/{owner}/roles", assign(a.roles["auditor"])).status_code == 403


def test_nobody_changes_their_own_access(a):
    api = a.owner()
    me = a.membership_id(a.owner_email)
    assert api.put(f"/memberships/{me}/roles", assign(a.roles["auditor"])).json()["code"] == "self_change"
    assert api.post(f"/memberships/{me}/remove", REASON).json()["code"] == "self_change"


def test_role_change_applies_to_the_next_request(a):
    address = a.member("auditor")
    api = a.api(address)
    assert api.get("/audit-events").status_code == 200
    r = a.owner().put(f"/memberships/{a.membership_id(address)}/roles", assign(a.roles["field_marketer"]))
    assert r.status_code == 200
    assert api.get("/audit-events").status_code == 403


def test_editing_a_custom_role_applies_to_the_next_request(a):
    owner = a.owner()
    role = custom(owner, "branch:read_all", "audit:read_all")
    api = a.api(a.member(role["id"]))
    assert api.get("/audit-events").status_code == 200
    body = {"name": role["name"], "permissions": ["branch:read_all"], "version": role["version"]}
    assert owner.put(f"/roles/{role['id']}", body).status_code == 200
    assert api.get("/audit-events").status_code == 403
    assert owner.put(f"/roles/{role['id']}", body).json()["code"] == "stale_version"


@pytest.mark.parametrize("command", ["suspend", "remove"])
def test_revoked_member_loses_access_immediately(a, command):
    address = a.member("auditor")
    api = a.api(address)
    r = a.owner().post(f"/memberships/{a.membership_id(address)}/{command}", REASON)
    assert r.status_code == 200
    assert api.get("/branches").json()["code"] == "not_a_member"
    assert api.me()["active_tenant"] is None


def test_suspend_and_reactivate(a):
    address = a.member("auditor")
    owner, member = a.owner(), a.membership_id(address)
    owner.post(f"/memberships/{member}/suspend", REASON)
    assert owner.post(f"/memberships/{member}/suspend", REASON).json()["code"] == "invalid_transition"
    assert owner.post(f"/memberships/{member}/reactivate", REASON).json()["status"] == "active"
    assert a.api(address).get("/audit-events").status_code == 200


def test_default_roles_are_immutable(a):
    role = a.roles["field_marketer"]
    body = {"name": "x2", "permissions": [], "version": 1}
    assert a.owner().put(f"/roles/{role}", body).json()["code"] == "system_role"
    assert a.owner().request("DELETE", f"/roles/{role}").json()["code"] == "system_role"


def test_role_in_use_cannot_be_deleted(a):
    api = a.owner()
    role = custom(api, "branch:read_all")
    a.member(role["id"])
    assert api.request("DELETE", f"/roles/{role['id']}").json()["code"] == "role_in_use"
    assert api.request("DELETE", f"/roles/{custom(api)['id']}").status_code == 204


def test_role_validation(a):
    api = a.owner()
    assert (
        api.post("/roles", {"name": "R1", "permissions": ["stock:steal"]}).json()["code"]
        == "unknown_permission"
    )
    assert api.post("/roles", {"name": "auditor", "permissions": []}).json()["code"] == "duplicate_name"


def test_marketer_cannot_see_people_roles_or_audit(a):
    api = a.api(a.member("field_marketer", mfa=False))
    for path in ("/memberships", "/roles", "/invitations", "/audit-events", "/tenants/current/subscription"):
        assert api.get(path).status_code == 403


def test_branch_scope(a):
    owner = a.owner()
    nbo = owner.post("/branches", {"code": "NBO", "name": "Nairobi"}).json()
    msa = owner.post("/branches", {"code": "MSA", "name": "Mombasa"}).json()
    # The role also holds rights that make no sense for one branch. Scoped, they must give nothing.
    lead = custom(owner, "branch:read_all", "branch:update", "audit:read_all", "membership:read_all")
    api = a.api(a.member(lead["id"], branch=nbo["id"]))
    assert [b["code"] for b in api.get("/branches").json()["items"]] == ["NBO"]
    assert api.patch(f"/branches/{nbo['id']}", {"town": "Westlands", "version": 1}).status_code == 200
    assert api.patch(f"/branches/{msa['id']}", {"town": "Nyali", "version": 1}).status_code == 404
    assert api.post("/branches", {"code": "KSM", "name": "Kisumu"}).status_code == 403
    assert api.get("/audit-events").status_code == 403
    assert api.get("/memberships").status_code == 403


def test_owner_cannot_be_branch_scoped(a):
    owner = a.owner()
    nbo = owner.post("/branches", {"code": "NBO", "name": "Nairobi"}).json()
    target = a.membership_id(a.member("auditor"))
    r = owner.put(f"/memberships/{target}/roles", assign(a.roles["tenant_owner"], nbo["id"]))
    assert r.json()["code"] == "invalid_scope"


def test_denial_is_audited(a):
    address = a.member("field_marketer")
    a.api(address).get("/roles")
    events = a.owner().get("/audit-events", params={"outcome": "denied"}).json()["items"]
    assert events[0]["action"] == "access.denied"
    assert events[0]["actor_email"] == address
    assert events[0]["changes"]["permission"] == "role:read_all"


def test_works_without_the_permission_cache(a, monkeypatch):
    import redis as redis_lib

    from app.core import redis

    broken = redis_lib.Redis(port=1, socket_connect_timeout=0.1)
    monkeypatch.setattr(redis, "cache", lambda: broken)
    assert a.owner().get("/roles").status_code == 200
