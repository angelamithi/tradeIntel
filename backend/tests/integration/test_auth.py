import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text, update

from app.core import redis
from app.core.config import get_settings
from app.core.db import uow
from app.domains.identity.models import RefreshToken, User
from app.workers.outbox import relay_once
from tests.conftest import admin
from tests.integration.helpers import ORIGIN, PASSWORD, Api, link_token, mails, make_user, unique


@pytest.fixture
def address():
    address = f"{unique('u')}@auth.example"
    make_user(address)
    return address


def drain():
    while relay_once():
        pass


def test_login_sets_http_only_cookies_and_returns_no_tokens(address):
    api = Api()
    r = api.post("/auth/login", {"email": address.upper(), "password": PASSWORD})
    assert r.json() == {"status": "authenticated", "mfa_token": None, "tokens": None}
    cookies = r.headers.get_list("set-cookie")
    assert len(cookies) == 2
    for c in cookies:
        assert "HttpOnly" in c and "samesite=strict" in c.lower()
    assert "Path=/api/v1/auth" in next(c for c in cookies if "refresh" in c)


def test_secure_cookie_names_in_deployed_configuration(address, monkeypatch):
    monkeypatch.setattr(get_settings(), "cookie_secure", True)
    r = Api().post("/auth/login", {"email": address, "password": PASSWORD})
    access, refresh = r.headers.get_list("set-cookie")
    assert access.startswith("__Host-ti_access=") and "Secure" in access and "Domain" not in access
    assert refresh.startswith("__Secure-ti_refresh=") and "Secure" in refresh


def test_failures_look_identical(address):
    inactive = f"{unique('u')}@auth.example"
    make_user(inactive)
    with uow("auth") as db:
        db.execute(update(User).where(User.email == inactive).values(is_active=False))
    answers = []
    for email, password in (("nobody@auth.example", PASSWORD), (address, "wrong"), (inactive, PASSWORD)):
        r = Api().post("/auth/login", {"email": email, "password": password})
        body = r.json()
        body.pop("correlation_id")
        answers.append((r.status_code, body))
    assert answers[0] == answers[1] == answers[2]
    assert answers[0][0] == 401


def test_login_throttled_per_account(address):
    for _ in range(5):
        assert Api().post("/auth/login", {"email": address, "password": "wrong"}).status_code == 401
    r = Api().post("/auth/login", {"email": address, "password": PASSWORD})
    assert r.status_code == 429
    assert r.headers["retry-after"]


def test_refresh_rotates_and_old_access_token_dies(address):
    api = Api().login(address)
    old_access, old_refresh = api.http.cookies["ti_access"], api.http.cookies["ti_refresh"]
    assert api.post("/auth/refresh").json() == {"tokens": None}
    assert api.http.cookies["ti_refresh"] != old_refresh
    assert api.get("/auth/me").status_code == 200
    r = Api().get("/auth/me", headers={"Cookie": f"ti_access={old_access}"})
    assert r.status_code == 401


def test_refresh_reuse_revokes_the_session(address):
    api = Api().login(address)
    stolen = api.http.cookies["ti_refresh"]
    api.post("/auth/refresh")
    thief = Api().post("/auth/refresh", headers={"Cookie": f"ti_refresh={stolen}"})
    assert thief.status_code == 401
    assert api.get("/auth/me").status_code == 401
    assert api.post("/auth/refresh").status_code == 401
    with uow("auth") as db:
        reason = db.execute(
            text("SELECT revoked_reason FROM sessions s JOIN users u ON u.id = s.user_id WHERE u.email = :e"),
            {"e": address},
        ).scalar()
    assert reason == "refresh_token_reuse"


def test_expired_refresh_token(address):
    api = Api().login(address)
    with uow("auth") as db:
        db.execute(update(RefreshToken).values(expires_at=func.now() - timedelta(seconds=1)))
    assert api.post("/auth/refresh").status_code == 401


def test_tokens_are_stored_hashed(address):
    api = Api().login(address)
    refresh = api.http.cookies["ti_refresh"]
    secret = api.http.cookies["ti_access"].split(".")[1]
    with uow("auth") as db:
        assert db.execute(select(RefreshToken).where(RefreshToken.token_hash == refresh)).first() is None
    stored = [redis.state().get(k) for k in admin(redis.state()).keys("session:*")]
    assert stored and all(secret not in s for s in stored)


def test_native_client_gets_tokens_in_body_only(address):
    api = Api()
    native = {"X-Client-Type": "native", "Origin": ""}
    r = api.post("/auth/login", {"email": address, "password": PASSWORD}, headers=native)
    tokens = r.json()["tokens"]
    assert not r.headers.get_list("set-cookie")
    bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert api.get("/auth/me", headers=bearer).status_code == 200
    r = api.post("/auth/refresh", {"refresh_token": tokens["refresh_token"]}, headers=native)
    assert r.json()["tokens"]["access_token"] != tokens["access_token"]


def test_browser_tokens_cannot_be_moved_to_another_transport(address):
    api = Api().login(address)
    access, refresh = api.http.cookies["ti_access"], api.http.cookies["ti_refresh"]
    assert Api().get("/auth/me", headers={"Authorization": f"Bearer {access}"}).status_code == 401
    r = Api().post("/auth/refresh", {"refresh_token": refresh}, headers={"X-Client-Type": "native"})
    assert r.status_code == 401 and "access_token" not in r.text


def test_logout_and_remote_revocation(address):
    first, second = Api().login(address), Api().login(address)
    listed = first.get("/auth/sessions").json()
    assert len(listed) == 2
    other = next(s["id"] for s in listed if not s["current"])
    assert first.post(f"/auth/sessions/{other}/revoke").status_code == 204
    assert second.get("/auth/me").status_code == 401
    assert first.post("/auth/logout").status_code == 204
    assert first.get("/auth/me").status_code == 401


def test_cannot_revoke_someone_elses_session(address):
    victim_address = f"{unique('u')}@auth.example"
    make_user(victim_address)
    victim = Api().login(victim_address)
    victim_session = victim.get("/auth/sessions").json()[0]["id"]
    assert Api().login(address).post(f"/auth/sessions/{victim_session}/revoke").status_code == 404
    assert victim.get("/auth/me").status_code == 200


def test_password_reset(address):
    api = Api().login(address)
    assert Api().post("/auth/password/forgot", {"email": address}).status_code == 202
    drain()
    (message,) = mails(address)
    token = link_token(message)
    new = "Jua-kali-asubuhi-7"
    assert Api().post("/auth/password/reset", {"token": token, "password": new}).status_code == 204
    assert api.get("/auth/me").status_code == 401, "a reset must end existing sessions"
    assert Api().post("/auth/password/reset", {"token": token, "password": new}).status_code == 422
    Api().login(address, new)


def test_password_reset_does_not_reveal_accounts():
    r = Api().post("/auth/password/forgot", {"email": "nobody@auth.example"})
    assert (r.status_code, r.text) == (202, "null")
    drain()
    assert mails("nobody@auth.example") == []


def test_reset_token_is_not_stored_in_outbox_or_database(address):
    Api().post("/auth/password/forgot", {"email": address})
    drain()
    token = link_token(mails(address)[0])
    with uow("worker") as db:
        payloads = db.execute(text("SELECT payload::text FROM outbox_events")).scalars().all()
    assert all(token not in p and address not in p for p in payloads)


def test_password_change_keeps_only_this_session(address):
    here, elsewhere = Api().login(address), Api().login(address)
    body = {"current_password": "wrong", "new_password": "Jua-kali-asubuhi-7"}
    assert here.post("/auth/password/change", body).json()["code"] == "invalid_password"
    assert here.post("/auth/password/change", {**body, "current_password": PASSWORD}).status_code == 204
    assert here.get("/auth/me").status_code == 200
    assert elsewhere.get("/auth/me").status_code == 401


def test_validation_errors_do_not_echo_input():
    r = Api().post("/auth/login", {"email": "not-an-email", "password": "my-secret-value"})
    assert r.status_code == 422
    assert "my-secret-value" not in r.text and "not-an-email" not in r.text


def test_problem_details_and_correlation_id():
    r = Api().get("/auth/me", headers={"X-Correlation-ID": "trace-12345678"})
    assert r.headers["content-type"] == "application/problem+json"
    assert r.headers["x-correlation-id"] == r.json()["correlation_id"] == "trace-12345678"
    bad = Api().get("/auth/me", headers={"X-Correlation-ID": 'bad"value\\'})
    assert bad.headers["x-correlation-id"] != 'bad"value\\'


def test_oversized_body_refused():
    http = Api().http
    big = json.dumps({"email": "a@b.example", "password": "x" * 2_000_000})
    r = http.post("/api/v1/auth/login", content=big, headers={"Origin": ORIGIN})
    assert r.status_code == 413

    def chunks():
        for _ in range(40):
            yield b"x" * 50_000

    r = http.post("/api/v1/auth/login", content=chunks(), headers={"Origin": ORIGIN})
    assert r.status_code == 413
