import time

import pyotp

from tests.integration.helpers import PASSWORD, Api, code, forget_totp, make_user, unique


def challenge(address):
    api = Api()
    r = api.post("/auth/login", {"email": address, "password": PASSWORD})
    assert r.json()["status"] == "mfa_required"
    assert not r.headers.get_list("set-cookie"), "the password alone must not open a session"
    return api, r.json()["mfa_token"]


def test_privileged_member_without_mfa_is_blocked_until_enrolment(a):
    address = a.member("tenant_administrator", mfa=False)
    api = a.api(address)
    me = api.me()
    assert me["tenant_blocked"] == "mfa_required" and me["active_tenant"] is None
    assert api.get("/tenants/current").json()["code"] == "mfa_required"

    assert api.post("/auth/mfa/enrol", {"password": "wrong"}).json()["code"] == "invalid_password"
    secret = api.post("/auth/mfa/enrol", {"password": PASSWORD}).json()["secret"]
    assert api.post("/auth/mfa/confirm", {"code": "000000"}).status_code == 422
    r = api.post("/auth/mfa/confirm", {"code": pyotp.TOTP(secret).now()})
    assert len(r.json()["recovery_codes"]) == 10
    assert api.me()["active_tenant"]["name"]
    assert api.get("/tenants/current").status_code == 200


def test_unprivileged_member_does_not_need_mfa(a):
    assert a.api(a.member("field_marketer", mfa=False)).get("/tenants/current").status_code == 200


def test_code_cannot_be_replayed():
    address = f"{unique('u')}@mfa.example"
    make_user(address, mfa=True)
    api, token = challenge(address)
    used = code()
    assert api.post("/auth/mfa/verify", {"mfa_token": token, "code": used}).status_code == 200
    api, token = challenge(address)
    r = api.post("/auth/mfa/verify", {"mfa_token": token, "code": used})
    assert r.json()["code"] == "invalid_mfa_code"


def test_challenge_is_single_use():
    address = f"{unique('u')}@mfa.example"
    make_user(address, mfa=True)
    api, token = challenge(address)
    assert api.post("/auth/mfa/verify", {"mfa_token": token, "code": code()}).status_code == 200
    forget_totp(address)
    r = api.post("/auth/mfa/verify", {"mfa_token": token, "code": code()})
    assert r.json()["code"] == "mfa_challenge_expired"


def test_guessing_is_limited_across_challenges():
    address = f"{unique('u')}@mfa.example"
    make_user(address, mfa=True)
    seen = []
    for _ in range(4):
        api, token = challenge(address)
        for _ in range(5):
            seen.append(api.post("/auth/mfa/verify", {"mfa_token": token, "code": "000000"}).status_code)
    assert seen[:15] == [401] * 15
    assert seen[15] == 429


def test_recovery_code_works_once():
    address = f"{unique('u')}@mfa.example"
    make_user(address)
    api = Api().login(address)
    secret = api.post("/auth/mfa/enrol", {"password": PASSWORD}).json()["secret"]
    codes = api.post("/auth/mfa/confirm", {"code": pyotp.TOTP(secret).at(int(time.time()))}).json()
    recovery = codes["recovery_codes"][0]
    api, token = challenge(address)
    assert api.post("/auth/mfa/verify", {"mfa_token": token, "code": recovery}).status_code == 200
    api, token = challenge(address)
    assert api.post("/auth/mfa/verify", {"mfa_token": token, "code": recovery}).status_code == 401


def test_enabling_mfa_ends_other_sessions():
    address = f"{unique('u')}@mfa.example"
    make_user(address)
    here, elsewhere = Api().login(address), Api().login(address)
    secret = here.post("/auth/mfa/enrol", {"password": PASSWORD}).json()["secret"]
    here.post("/auth/mfa/confirm", {"code": pyotp.TOTP(secret).now()})
    assert here.get("/auth/me").status_code == 200
    assert elsewhere.get("/auth/me").status_code == 401


def test_disabling_mfa_removes_privileged_access(a):
    api = a.owner()
    assert api.post("/auth/mfa/disable", {"password": PASSWORD}).status_code == 200
    assert api.me()["tenant_blocked"] == "mfa_required"
