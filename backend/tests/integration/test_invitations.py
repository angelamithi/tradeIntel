from sqlalchemy import text

from app.core.db import uow
from app.workers.outbox import relay_once
from tests.integration.helpers import PASSWORD, Api, link_token, mails, make_user, make_world, unique


def drain():
    while relay_once(50):
        pass


def invite(world, address, role="field_marketer"):
    r = world.owner().post("/invitations", {"email": address, "roles": [{"role_id": str(world.roles[role])}]})
    assert r.status_code == 201, r.text
    drain()
    return r.json()


def token_for(address):
    return link_token(mails(address)[-1])


def test_new_person_joins(a):
    address = f"{unique('n')}@new.example"
    invite(a, address)
    token = token_for(address)
    seen = Api().post("/auth/invitations/inspect", {"token": token}).json()
    assert seen == {
        "tenant_name": f"Tenant {a.slug}",
        "email": address,
        "roles": ["Field marketer"],
        "account_exists": False,
    }
    assert (
        Api().post("/auth/invitations/accept", {"token": token}).json()["code"] == "account_details_required"
    )
    body = {"token": token, "full_name": "Zawadi Test", "password": PASSWORD}
    assert Api().post("/auth/invitations/accept", body).status_code == 204
    me = Api().login(address).me()
    assert me["active_tenant"]["id"] == str(a.tenant_id)
    assert me["active_tenant"]["roles"] == ["Field marketer"]
    assert Api().post("/auth/invitations/accept", body).json()["code"] == "invalid_invitation"


def test_existing_account_must_be_signed_in_as_invitee(a, b):
    address = a.member("auditor")
    invite(b, address)
    token = token_for(address)
    body = {"token": token, "full_name": "Attacker", "password": "Different-pass-99"}
    assert Api().post("/auth/invitations/accept", body).json()["code"] == "invitation_sign_in_required"
    other = a.owner().post("/auth/invitations/accept", body)
    assert other.json()["code"] == "invitation_sign_in_required"
    api = a.api(address)
    assert api.post("/auth/invitations/accept", {"token": token}).status_code == 204
    assert len(api.me()["memberships"]) == 2
    Api().login(address)  # The password was not replaced.


def test_token_is_stored_only_as_a_hash(a):
    address = f"{unique('n')}@new.example"
    invite(a, address)
    token = token_for(address)
    with uow("app", tenant_id=a.tenant_id) as db:
        dump = db.execute(text("SELECT coalesce(json_agg(i)::text, '') FROM invitations i")).scalar()
    assert token not in dump
    assert token not in a.owner().get("/invitations").text


def test_revoked_expired_and_resent_links(a):
    owner = a.owner()
    address = f"{unique('n')}@new.example"
    inv = invite(a, address)
    first = token_for(address)
    owner.post(f"/invitations/{inv['id']}/resend")
    drain()
    second = token_for(address)
    inspect = "/auth/invitations/inspect"
    assert Api().post(inspect, {"token": first}).status_code == 404
    assert Api().post(inspect, {"token": second}).status_code == 200
    with uow("app", tenant_id=a.tenant_id) as db:
        db.execute(
            text("UPDATE invitations SET expires_at = now() - interval '1 minute' WHERE status = 'pending'")
        )
    assert Api().post(inspect, {"token": second}).status_code == 404
    assert owner.get("/invitations").json()["items"][0]["status"] == "expired"
    # An expired invitation does not block a new one.
    again = invite(a, address)
    assert owner.post(f"/invitations/{again['id']}/revoke").status_code == 204
    assert Api().post(inspect, {"token": token_for(address)}).status_code == 404


def test_duplicates_refused(a):
    address = f"{unique('n')}@new.example"
    invite(a, address)
    body = {"email": address, "roles": [{"role_id": str(a.roles["auditor"])}]}
    assert a.owner().post("/invitations", body).json()["code"] == "already_invited"
    body["email"] = a.owner_email
    assert a.owner().post("/invitations", body).json()["code"] == "already_member"


def test_inviting_does_not_reveal_accounts_elsewhere(a, b):
    known, unknown = b.member("auditor"), f"{unique('n')}@new.example"
    make_user(f"{unique('z')}@z.example")
    answers = []
    for address in (known, unknown):
        body = (
            a.owner()
            .post("/invitations", {"email": address, "roles": [{"role_id": str(a.roles["auditor"])}]})
            .json()
        )
        answers.append(
            {k: v for k, v in body.items() if k not in ("id", "email", "created_at", "expires_at")}
        )
    assert answers[0] == answers[1]


def test_seat_limit_counts_pending_invitations():
    world = make_world(seats=2)
    invite(world, f"{unique('n')}@new.example")
    body = {"email": f"{unique('n')}@new.example", "roles": [{"role_id": str(world.roles["auditor"])}]}
    assert world.owner().post("/invitations", body).json()["code"] == "seat_limit_reached"


def test_removed_member_can_be_invited_again(a):
    address = a.member("auditor")
    member = a.membership_id(address)
    a.owner().post(f"/memberships/{member}/remove", {"reason": "Contract ended"})
    invite(a, address, "field_marketer")
    api = Api().login(address)
    assert api.post("/auth/invitations/accept", {"token": token_for(address)}).status_code == 204
    row = a.owner().get(f"/memberships/{member}").json()
    assert row["status"] == "active" and [r["role_name"] for r in row["roles"]] == ["Field marketer"]
