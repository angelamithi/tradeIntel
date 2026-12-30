"""Isolation enforced by PostgreSQL itself, with no application filter in the way."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from app.core.db import get_sessionmaker, uow
from tests.integration.helpers import owner_engine, platform_admin

READABLE_BY_APP = (
    "tenants",
    "subscriptions",
    "usage_counters",
    "branches",
    "memberships",
    "roles",
    "role_permissions",
    "membership_roles",
    "invitations",
    "invitation_roles",
    "audit_events",
    "idempotency_records",
)


def scalar(db, sql, **params):
    return db.execute(text(sql), params).scalar()


def test_no_context_sees_nothing(a):
    with get_sessionmaker("app")() as db:
        for table in READABLE_BY_APP:
            assert scalar(db, f"SELECT count(*) FROM {table}") == 0, table
        assert scalar(db, "SELECT count(id) FROM users") == 0


def test_unfiltered_queries_return_only_own_tenant(a, b):
    with uow("app", tenant_id=a.tenant_id) as db:
        for table in READABLE_BY_APP:
            column = "id" if table == "tenants" else "tenant_id"
            seen = {r[0] for r in db.execute(text(f"SELECT DISTINCT {column} FROM {table}"))}
            assert seen <= {a.tenant_id}, table
        assert scalar(db, "SELECT count(*) FROM roles") == 10


def test_shared_user_does_not_expose_other_membership(a, b):
    """A person in both tenants must appear once, even while they are the one asking."""
    shared = a.member("auditor")
    b.member("field_marketer", address=shared)
    with uow("auth") as db:
        user_id = scalar(db, "SELECT id FROM users WHERE email = :e", e=shared)
    for plane in ("app", "auth"):
        with uow(plane, tenant_id=a.tenant_id, user_id=user_id) as db:
            rows = db.execute(
                text("SELECT tenant_id FROM memberships WHERE user_id = :u"), {"u": user_id}
            ).all()
            assert rows == [(a.tenant_id,)]
    with uow("auth", user_id=user_id) as db:
        assert scalar(db, "SELECT count(*) FROM memberships") == 2


def test_cannot_write_into_other_tenant(a, b):
    with pytest.raises(ProgrammingError, match="row-level security"), uow("app", tenant_id=a.tenant_id) as db:
        db.execute(
            text("INSERT INTO branches (id, tenant_id, code, name) VALUES (:i, :t, 'X1', 'x')"),
            {"i": uuid4(), "t": b.tenant_id},
        )


def test_cannot_move_row_to_other_tenant(a, b):
    with uow("app", tenant_id=a.tenant_id) as db:
        db.execute(
            text("INSERT INTO branches (id, tenant_id, code, name) VALUES (:i, :t, 'X1', 'x')"),
            {"i": uuid4(), "t": a.tenant_id},
        )
    with pytest.raises(ProgrammingError, match="row-level security"), uow("app", tenant_id=a.tenant_id) as db:
        db.execute(text("UPDATE branches SET tenant_id = :t"), {"t": b.tenant_id})


def test_update_and_delete_of_other_tenant_touch_nothing(a, b):
    with uow("app", tenant_id=a.tenant_id) as db:
        assert (
            db.execute(text("UPDATE roles SET name = 'x' WHERE tenant_id = :t"), {"t": b.tenant_id}).rowcount
            == 0
        )
        assert db.execute(text("DELETE FROM roles WHERE tenant_id = :t"), {"t": b.tenant_id}).rowcount == 0


def test_composite_foreign_key_blocks_cross_tenant_link(a, b):
    """Row security is satisfied here; only the composite key stops the link."""
    with uow("app", tenant_id=a.tenant_id) as db:
        member = scalar(db, "SELECT id FROM memberships LIMIT 1")
    with pytest.raises(IntegrityError, match="foreign key"), uow("app", tenant_id=a.tenant_id) as db:
        db.execute(
            text(
                "INSERT INTO membership_roles (id, tenant_id, membership_id, role_id, scope_type) "
                "VALUES (:i, :t, :m, :r, 'tenant')"
            ),
            {"i": uuid4(), "t": a.tenant_id, "m": member, "r": b.roles["auditor"]},
        )


@pytest.mark.parametrize(
    "plane,sql",
    [
        ("app", "SELECT password_hash FROM users"),
        ("app", "SELECT * FROM user_mfa"),
        ("app", "SELECT * FROM sessions"),
        ("app", "SELECT * FROM refresh_tokens"),
        ("app", "SELECT * FROM platform_audit_events"),
        ("app", "SELECT * FROM outbox_events"),
        (
            "app",
            "INSERT INTO memberships (id, tenant_id, user_id, status) SELECT gen_random_uuid(), id, id, 'active' FROM tenants",
        ),
        ("app", "UPDATE tenants SET status = 'active'"),
        ("app", "UPDATE subscriptions SET seat_limit = 9999"),
        ("app", "INSERT INTO system_role_permissions VALUES ('field_marketer', 'role:manage')"),
        ("app", "UPDATE audit_events SET action = 'x'"),
        ("app", "DELETE FROM audit_events"),
        ("auth", "SELECT * FROM branches"),
        ("auth", "SELECT * FROM audit_events"),
        ("auth", "INSERT INTO platform_admins (user_id) SELECT id FROM users LIMIT 1"),
        ("platform", "SELECT * FROM memberships"),
        ("platform", "SELECT * FROM branches"),
        ("platform", "SELECT * FROM audit_events"),
        ("platform", "SELECT * FROM invitations"),
        ("platform", "SELECT password_hash FROM users"),
        ("platform", "UPDATE tenants SET created_at = now()"),
        ("platform", "INSERT INTO platform_admins (user_id) SELECT id FROM users LIMIT 1"),
        ("worker", "SELECT * FROM users"),
        ("worker", "SELECT * FROM tenants"),
    ],
)
def test_grants_deny(plane, sql):
    with pytest.raises(ProgrammingError, match="permission denied"), uow(plane) as db:
        db.execute(text(sql))


def test_platform_cannot_invite_itself_into_existing_tenant(a):
    _, admin_id = platform_admin()
    with pytest.raises(ProgrammingError, match="row-level security"), uow("platform", user_id=admin_id) as db:
        db.execute(
            text(
                "INSERT INTO invitations (id, tenant_id, email, status, expires_at, invited_by_user_id) "
                "VALUES (:i, :t, 'x@y.example', 'pending', now() + interval '1 day', :u)"
            ),
            {"i": uuid4(), "t": a.tenant_id, "u": admin_id},
        )


def test_platform_sees_only_platform_staff(a):
    with uow("platform") as db:
        assert scalar(db, "SELECT count(id) FROM users WHERE email = :e", e=a.owner_email) == 0
        assert scalar(db, "SELECT count(id) FROM users") >= 1


def test_platform_cannot_forge_user_audit_events(a):
    with pytest.raises(ProgrammingError, match="row-level security"), uow("platform") as db:
        db.execute(
            text(
                "INSERT INTO audit_events (id, tenant_id, actor_type, action, outcome) "
                "VALUES (:i, :t, 'user', 'x', 'success')"
            ),
            {"i": uuid4(), "t": a.tenant_id},
        )


@pytest.mark.parametrize("statement", ["UPDATE {t} SET action = 'x'", "DELETE FROM {t}", "TRUNCATE {t}"])
@pytest.mark.parametrize("table", ["audit_events", "platform_audit_events", "identity_audit_events"])
def test_audit_is_append_only_even_for_the_owner(a, table, statement):
    engine = owner_engine()
    with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
        # Without tenant context the owner matches no audit_events row, so set it to reach the trigger.
        conn.execute(text("CREATE POLICY probe ON audit_events TO ti_owner USING (true)"))
        conn.execute(text(statement.format(t=table)))
    engine.dispose()
