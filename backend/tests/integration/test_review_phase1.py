"""Regression tests for problems found in the Phase 1 review (docs/reviews/phase-1-review.md)."""

import io
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout

import pytest
import structlog
from sqlalchemy import text, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.db import uow
from app.domains.identity import service as identity
from app.domains.identity.models import User
from app.security import crypto
from app.workers.outbox import relay_once
from tests.integration.helpers import (
    PASSWORD,
    Api,
    code,
    link_token,
    mails,
    make_user,
    owner_engine,
    platform_admin,
    unique,
)

NEW = "Jua-kali-asubuhi-7"


def drain():
    while relay_once(50):
        pass


def test_r01_parallel_guesses_cannot_pass_the_throttle():
    """The counter was read before and written after the check, so guesses sent together all got through."""
    address = f"{unique('u')}@review.example"
    make_user(address)
    with ThreadPoolExecutor(14) as pool:
        codes = list(
            pool.map(
                lambda _: Api().post("/auth/login", {"email": address, "password": "wrong"}).status_code,
                range(14),
            )
        )
    assert (codes.count(401), codes.count(429)) == (5, 9)


def test_r02_password_reset_beats_a_login_in_progress(monkeypatch):
    """A login that had already checked the old password opened a session after the reset had revoked all."""
    address = f"{unique('u')}@review.example"
    user_id = make_user(address)
    with uow("auth") as db:
        _, token = identity.create_reset_token(db, user_id)
    checked, go = threading.Event(), threading.Event()
    original = identity.open_session

    def slow_open(*args, **kwargs):
        checked.set()
        go.wait(1.5)
        return original(*args, **kwargs)

    monkeypatch.setattr(identity, "open_session", slow_open)
    api = Api()
    with ThreadPoolExecutor(2) as pool:
        login = pool.submit(api.post, "/auth/login", {"email": address, "password": PASSWORD})
        assert checked.wait(5)
        reset = pool.submit(Api().post, "/auth/password/reset", {"token": token, "password": NEW})
        assert reset.result(10).status_code == 204
        go.set()
        login.result(10)
    assert api.get("/auth/me").status_code == 401


def test_r03_mfa_challenge_dies_with_the_password():
    """The challenge from an old password stayed usable for five minutes after a reset."""
    address = f"{unique('u')}@review.example"
    user_id = make_user(address, mfa=True)
    api = Api()
    challenge = api.post("/auth/login", {"email": address, "password": PASSWORD}).json()["mfa_token"]
    with uow("auth") as db:
        _, token = identity.create_reset_token(db, user_id)
    assert Api().post("/auth/password/reset", {"token": token, "password": NEW}).status_code == 204
    r = api.post("/auth/mfa/verify", {"mfa_token": challenge, "code": code()})
    assert r.json()["code"] == "mfa_challenge_expired"


def test_r04_database_errors_do_not_log_values():
    """SQLAlchemy puts bound parameters in its messages, so a failure could log addresses and hashes."""
    out = io.StringIO()
    with redirect_stdout(out):
        logger = structlog.wrap_logger(
            structlog.PrintLogger(out), processors=structlog.get_config()["processors"]
        )
        try:
            with uow("auth") as db:
                db.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, password_hash) VALUES (null, :e, 'x', :h)"
                    ),
                    {"e": "private.person@review.example", "h": "$argon2id$very-secret"},
                )
        except SQLAlchemyError:
            logger.exception("boom")
    logged = out.getvalue()
    assert "NotNullViolation" in logged or "IntegrityError" in logged
    assert "private.person" not in logged and "argon2id" not in logged
    assert json.loads(logged.strip().splitlines()[-1])["event"] == "boom"
    assert logging.getLogger("uvicorn.access").disabled


@pytest.mark.parametrize("value", ["a\u0000b", "bad \ud800 surrogate"])
def test_r05_unstorable_text_is_a_validation_error(a, value):
    api = a.owner()
    body = json.dumps({"code": "NBO", "name": value})
    r = api.request("POST", "/branches", content=body, headers={"Content-Type": "application/json"})
    assert r.status_code == 422, r.text
    r = api.get("/memberships", params={"q": "a\u0000b"})
    assert r.status_code == 422


def test_r06_disabled_account_loses_tenant_access_at_once(a):
    address = a.member("auditor")
    api = a.api(address)
    with uow("auth") as db:
        db.execute(update(User).where(User.email == address).values(is_active=False))
    assert api.get("/branches").status_code == 403


def test_r07_refresh_and_rotation_do_not_deadlock(a):
    """They locked the session and the refresh token in opposite order."""
    for _ in range(12):
        api = a.owner()
        cookie = {"Cookie": "; ".join(f"{k}={v}" for k, v in api.http.cookies.items())}
        calls = [
            lambda c=cookie: Api().post("/auth/refresh", headers=c),
            lambda c=cookie, x=api.csrf: Api().post(
                "/auth/switch-tenant", {"tenant_id": str(a.tenant_id)}, headers={**c, "X-CSRF-Token": x}
            ),
        ]
        with ThreadPoolExecutor(2) as pool:
            codes = {f.result().status_code for f in [pool.submit(c) for c in calls]}
        assert 503 not in codes and 500 not in codes


def test_r08_removing_an_administrator_voids_their_open_invitations(a):
    """Otherwise someone about to be removed can invite an accomplice who joins afterwards."""
    admin = a.member("tenant_administrator")
    accomplice = f"{unique('x')}@review.example"
    r = a.api(admin).post(
        "/invitations", {"email": accomplice, "roles": [{"role_id": str(a.roles["tenant_administrator"])}]}
    )
    assert r.status_code == 201
    drain()
    a.owner().post(f"/memberships/{a.membership_id(admin)}/remove", {"reason": "Dismissed"})
    token = link_token(mails(accomplice)[-1])
    assert Api().post("/auth/invitations/inspect", {"token": token}).status_code == 404


def test_r09_platform_can_correct_the_owner_address_before_anyone_joined():
    admin = Api().login(platform_admin()[0])
    wrong, right = f"{unique('w')}@review.example", f"{unique('r')}@review.example"
    tenant = admin.post(
        "/platform/tenants", {"name": "Typo Ltd", "slug": unique("typo"), "owner_email": wrong}
    ).json()
    drain()
    old = link_token(mails(wrong)[-1])
    r = admin.post(f"/platform/tenants/{tenant['id']}/renew-owner-invitation", {"owner_email": right})
    assert r.status_code == 200, r.text
    drain()
    assert Api().post("/auth/invitations/inspect", {"token": old}).status_code == 404
    seen = Api().post("/auth/invitations/inspect", {"token": link_token(mails(right)[-1])}).json()
    assert seen["email"] == right and seen["roles"] == ["Tenant owner"]


def test_r09_platform_cannot_use_it_to_enter_a_tenant_in_use(a):
    admin = Api().login(platform_admin()[0])
    mine = f"{unique('evil')}@review.example"
    r = admin.post(f"/platform/tenants/{a.tenant_id}/renew-owner-invitation", {"owner_email": mine})
    assert r.json()["code"] == "tenant_in_use"
    # Even a forged event must do nothing once somebody has joined.
    with uow("platform") as db:
        db.execute(
            text(
                "INSERT INTO outbox_events (id, tenant_id, event_type, payload) "
                "VALUES (gen_random_uuid(), :t, 'owner_invitation.renew', '{}')"
            ),
            {"t": a.tenant_id},
        )
    drain()
    assert (
        mails(mine) == []
        and a.owner().get("/invitations", params={"pending_only": True}).json()["items"] == []
    )


def test_r10_old_encryption_key_can_be_retired(monkeypatch):
    from cryptography.fernet import Fernet
    from pydantic import SecretStr

    from app.cli import reencrypt_secrets
    from app.core.config import get_settings

    address = f"{unique('u')}@review.example"
    make_user(address, mfa=True)
    old = get_settings().encryption_keys.get_secret_value()
    new = Fernet.generate_key().decode()

    def use(keys):
        monkeypatch.setattr(get_settings(), "encryption_keys", SecretStr(keys))
        crypto._fernet.cache_clear()

    try:
        use(f"{new},{old}")
        assert reencrypt_secrets() >= 1
        use(new)
        Api().login(address)
    finally:
        use(f"{old},{new}")
        reencrypt_secrets()
        monkeypatch.undo()
        crypto._fernet.cache_clear()


def test_r11_operator_can_reset_lost_mfa():
    from app.cli import reset_mfa

    address = f"{unique('u')}@review.example"
    make_user(address, mfa=True)
    api = Api().login(address)
    reset_mfa(address)
    assert api.get("/auth/me").status_code == 401
    r = Api().post("/auth/login", {"email": address, "password": PASSWORD})
    assert r.json()["status"] == "authenticated"


def test_r12_old_idempotency_records_are_purged(a):
    from app.workers.celery_app import purge

    api = a.owner()
    api.post("/branches", {"code": "NBO", "name": "Nairobi"}, headers={"Idempotency-Key": "review-key-1"})
    api.post("/branches", {"code": "MSA", "name": "Mombasa"}, headers={"Idempotency-Key": "review-key-2"})
    with uow("app", tenant_id=a.tenant_id) as db:
        db.execute(
            text(
                "UPDATE idempotency_records SET created_at = now() - interval '8 days' WHERE key = 'review-key-1'"
            )
        )
    purge.apply(throw=True)
    with uow("app", tenant_id=a.tenant_id) as db:
        assert db.execute(text("SELECT key FROM idempotency_records")).scalars().all() == ["review-key-2"]


def test_r13_lists_have_an_index_for_their_sort_order():
    engine = owner_engine()
    with engine.connect() as conn:
        indexes = (
            conn.execute(text("SELECT indexdef FROM pg_indexes WHERE schemaname = 'public'")).scalars().all()
        )
    engine.dispose()
    for table in ("memberships", "invitations", "branches"):
        assert any(f".{table} " in i and "(tenant_id, created_at, id)" in i for i in indexes), table
    assert any(".tenants " in i and "(created_at, id)" in i for i in indexes)


def test_r14_waiting_for_a_lock_is_bounded(a):
    api = a.owner()
    with uow("app", tenant_id=a.tenant_id) as db:
        db.execute(text("UPDATE tenants SET authz_version = authz_version"))
        r = api.post("/roles", {"name": "Blocked", "permissions": []})
    assert r.status_code == 503


def test_r15_environment_must_be_chosen(monkeypatch):
    """The default was development, so a forgotten variable would have run production with sandbox mail."""
    from pydantic import ValidationError

    from app.core.config import Settings

    monkeypatch.delenv("TI_ENV")
    with pytest.raises(ValidationError, match="env"):
        Settings()


def test_r16_trials_end_by_themselves():
    from app.workers.celery_app import purge

    admin = Api().login(platform_admin()[0])
    body = {"name": "Trial Ltd", "slug": unique("trial"), "owner_email": "x@trial.example", "trial_days": 1}
    tenant = admin.post("/platform/tenants", body).json()
    with uow("platform") as db:
        db.execute(
            text("UPDATE subscriptions SET trial_ends_at = now() - interval '1 minute' WHERE tenant_id = :t"),
            {"t": tenant["id"]},
        )
    purge.apply(throw=True)
    after = admin.get(f"/platform/tenants/{tenant['id']}").json()
    assert (after["status"], after["status_reason"]) == ("suspended", "Trial ended")
