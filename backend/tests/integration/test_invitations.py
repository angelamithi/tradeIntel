from sqlalchemy import select, text

from app.cli import add_mfa
from app.core.db import uow
from app.domains.identity.models import User
from app.workers.outbox import relay_once
from tests.integration.helpers import PASSWORD, TOTP, Api, link_token, mails, make_user, make_world, unique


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


def add_by_hand(world, address, role="field_marketer"):
    r = world.owner().post(
        "/invitations/by-hand", {"email": address, "roles": [{"role_id": str(world.roles[role])}]}
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_person_added_by_hand_chooses_their_own_password(a):
    address = f"{unique('h')}@new.example"
    made = add_by_hand(a, address)
    drain()
    assert mails(address) == []
    temporary = made["temporary_password"]
    assert made["invitation"]["by_hand"] and "temporary_password" not in made["invitation"]

    # The normal sign-in page. Nobody is signed in by it, and no cookie is set.
    api = Api()
    r = api.post("/auth/login", {"email": address, "password": temporary})
    assert r.json() == {"status": "join", "mfa_token": None, "tokens": None} and not api.http.cookies
    body = {"token": temporary, "full_name": "Zawadi Test", "password": PASSWORD}
    assert api.post("/auth/invitations/accept", body).status_code == 204
    assert Api().login(address).me()["active_tenant"]["roles"] == ["Field marketer"]

    again = Api().post("/auth/login", {"email": address, "password": temporary})
    assert again.json()["code"] == "invalid_credentials"


def test_temporary_password_works_only_with_its_address_and_is_not_stored(a, b):
    address = f"{unique('h')}@new.example"
    temporary = add_by_hand(a, address)["temporary_password"]
    for other in (a.owner_email, b.owner_email, f"{unique('n')}@new.example"):
        r = Api().post("/auth/login", {"email": other, "password": temporary})
        assert r.json()["code"] == "invalid_credentials"
    with uow("app", tenant_id=a.tenant_id) as db:
        dump = db.execute(text("SELECT string_agg(i::text, '') FROM invitations i")).scalar_one()
        trail = db.execute(text("SELECT string_agg(e::text, '') FROM audit_events e")).scalar_one()
    assert temporary not in dump + trail


def test_new_temporary_password_ends_the_link_and_the_other_way_round(a):
    address = f"{unique('h')}@new.example"
    sent = invite(a, address)
    link = token_for(address)
    path = f"/invitations/{sent['id']}"
    first = a.owner().post(f"{path}/temporary-password").json()["temporary_password"]
    second = a.owner().post(f"{path}/temporary-password").json()["temporary_password"]
    inspect = "/auth/invitations/inspect"
    assert [Api().post(inspect, {"token": t}).status_code for t in (link, first, second)] == [404, 404, 200]
    assert a.owner().post(f"{path}/resend").json()["by_hand"] is False
    drain()
    assert Api().post(inspect, {"token": second}).status_code == 404
    assert Api().post(inspect, {"token": token_for(address)}).status_code == 200


def test_waiting_email_does_not_end_a_temporary_password(a):
    address = f"{unique('h')}@new.example"
    body = {"email": address, "roles": [{"role_id": str(a.roles["field_marketer"])}]}
    sent = a.owner().post("/invitations", body).json()  # Not sent yet
    made = a.owner().post(f"/invitations/{sent['id']}/temporary-password").json()
    drain()
    assert mails(address) == []
    r = Api().post("/auth/login", {"email": address, "password": made["temporary_password"]})
    assert r.json()["status"] == "join"


def test_adding_by_hand_has_the_same_limits(a, b):
    marketer = a.api(a.member("field_marketer"))
    body = {"email": f"{unique('h')}@new.example", "roles": [{"role_id": str(a.roles["auditor"])}]}
    assert marketer.post("/invitations/by-hand", body).status_code == 403
    foreign = invite(b, f"{unique('h')}@new.example")["id"]
    assert a.owner().post(f"/invitations/{foreign}/temporary-password").status_code == 404
    body["roles"] = [{"role_id": str(b.roles["auditor"])}]
    assert a.owner().post("/invitations/by-hand", body).status_code == 422
    # The answer does not tell whether the address has an account elsewhere.
    answers = [
        {
            k: v
            for k, v in add_by_hand(a, address)["invitation"].items()
            if k in ("status", "sent_at", "roles")
        }
        for address in (b.member("auditor"), f"{unique('h')}@new.example")
    ]
    assert answers[0] == answers[1]
    small = make_world(seats=1)
    body["roles"] = [{"role_id": str(small.roles["auditor"])}]
    assert small.owner().post("/invitations/by-hand", body).json()["code"] == "seat_limit_reached"


def test_existing_account_keeps_its_password_when_added_by_hand(a, b):
    address = a.member("auditor")
    temporary = add_by_hand(b, address)["temporary_password"]
    assert Api().post("/auth/login", {"email": address, "password": temporary}).json()["status"] == "join"
    body = {"token": temporary, "full_name": "Attacker", "password": "Different-pass-99"}
    assert Api().post("/auth/invitations/accept", body).json()["code"] == "invitation_sign_in_required"
    api = a.api(address)
    assert api.post("/auth/invitations/accept", {"token": temporary}).status_code == 204
    assert len(api.me()["memberships"]) == 2


def test_address_claimed_by_somebody_else_goes_back_to_its_holder(a):
    """Whoever adds a person could join in their place and set up a second factor. The mailbox decides."""
    address = f"{unique('h')}@victim.example"
    temporary = add_by_hand(a, address)["temporary_password"]
    body = {"token": temporary, "full_name": "Not Them", "password": "Taken-over-99x"}
    assert Api().post("/auth/invitations/accept", body).status_code == 204
    with uow("auth") as db:
        user = db.execute(select(User).where(User.email == address)).scalar_one()
        add_mfa(user.id, TOTP, db)
    taken = Api().login(address, "Taken-over-99x")
    Api().post("/auth/password/forgot", {"email": address})
    drain()
    reset = {"token": token_for(address), "password": PASSWORD}
    assert Api().post("/auth/password/reset", reset).status_code == 204
    assert taken.get("/auth/me").status_code == 401
    r = Api().post("/auth/login", {"email": address, "password": PASSWORD})
    assert r.json()["status"] == "authenticated"  # Without the other person's second factor
