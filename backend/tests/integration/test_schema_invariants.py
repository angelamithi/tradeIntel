"""Checks isolation rules against the live catalogue, so a new table cannot quietly break them."""

import subprocess
import sys

import pytest
from sqlalchemy import text

from tests.conftest import ROOT
from tests.integration.helpers import owner_engine

RUNTIME = ("ti_auth", "ti_app", "ti_platform", "ti_worker")
# Transport table: tenant_id is null for identity events, and only the relay can read it.
NULLABLE_TENANT = {"outbox_events"}
# Tables with a tenant reference that is not ownership.
NOT_TENANT_OWNED = {"sessions"}


@pytest.fixture(scope="module")
def conn():
    engine = owner_engine()
    with engine.connect() as c:
        yield c
    engine.dispose()


def tenant_tables(conn):
    return {
        r[0]: r[1]
        for r in conn.execute(
            text(
                "SELECT table_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = 'tenant_id'"
            )
        )
    }


def test_tenant_tables_force_rls(conn):
    tables = tenant_tables(conn)
    assert len(tables) >= 11
    flags = {
        r[0]: (r[1], r[2])
        for r in conn.execute(
            text("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relkind = 'r'")
        )
    }
    for table in [*tables, "tenants", "users"]:
        assert flags[table] == (True, True), table


def test_tenant_id_not_null(conn):
    nullable = {t for t, n in tenant_tables(conn).items() if n == "YES"}
    assert nullable == NULLABLE_TENANT


def test_foreign_keys_between_tenant_tables_include_tenant_id(conn):
    owned = set(tenant_tables(conn)) - NULLABLE_TENANT
    rows = conn.execute(
        text(
            """SELECT c.conname, s.relname, t.relname,
                 (SELECT array_agg(a.attname::text) FROM pg_attribute a
                  WHERE a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey))
               FROM pg_constraint c JOIN pg_class s ON s.oid = c.conrelid JOIN pg_class t ON t.oid = c.confrelid
               WHERE c.contype = 'f'"""
        )
    ).all()
    checked = 0
    for name, source, target, columns in rows:
        if source in owned and target in owned:
            checked += 1
            assert "tenant_id" in columns, f"{name} could link two tenants"
    assert checked >= 7


def test_runtime_roles_have_no_special_powers(conn):
    rows = conn.execute(
        text(
            "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles "
            "WHERE rolname LIKE 'ti\\_%'"
        )
    ).all()
    assert {r[0] for r in rows} == {*RUNTIME, "ti_owner", "ti_monitor"}
    assert not any(any(r[1:]) for r in rows)
    owners = conn.execute(text("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")).all()
    assert owners == [("ti_owner",)]


def test_no_table_is_granted_to_public(conn):
    granted = conn.execute(
        text(
            "SELECT table_name FROM information_schema.role_table_grants WHERE grantee = 'PUBLIC' AND table_schema = 'public'"
        )
    ).all()
    assert granted == []


def test_policies_without_tenant_condition_are_known(conn):
    """A new USING (true) policy must be added here on purpose."""
    rows = conn.execute(
        text(
            "SELECT tablename, policyname, roles::text FROM pg_policies WHERE qual = 'true' OR with_check = 'true'"
        )
    ).all()
    assert {tuple(r) for r in rows} == {
        ("users", "identity_plane", "{ti_auth}"),
        ("tenants", "platform_metadata", "{ti_platform}"),
        ("subscriptions", "platform_metadata", "{ti_platform}"),
        ("usage_counters", "platform_read", "{ti_platform}"),
        ("outbox_events", "relay", "{ti_worker}"),
        # Phase 8. Columns are limited by grants: the platform sees no content of a record.
        ("ai_usage", "platform_counts", "{ti_platform}"),
        ("charges", "platform_manages", "{ti_platform}"),
        ("closures", "platform_manages", "{ti_platform}"),
        ("closures", "only_asks", "{ti_app}"),  # Restrictive, on top of tenant_isolation
        ("outbox_events", "platform_watches", "{ti_platform}"),
        ("support_access", "platform_reads", "{ti_platform}"),
        ("support_access", "platform_ends", "{ti_platform}"),
    }


def test_models_match_migrations():
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "check"], cwd=ROOT / "backend", capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_permission_catalogue_matches_code(conn):
    from app.security.permissions import PERMISSIONS, SYSTEM_ROLES

    rows = conn.execute(text("SELECT code, description, privileged, branch_scopable FROM permissions")).all()
    assert {tuple(r) for r in rows} == {tuple(p) for p in PERMISSIONS}
    pairs = conn.execute(text("SELECT system_key, permission_code FROM system_role_permissions")).all()
    assert {tuple(r) for r in pairs} == {(r.key, c) for r in SYSTEM_ROLES for c in r.permissions}


def test_erasing_reaches_every_table_and_only_as_the_owner(conn):
    """A new table with a tenant needs `CREATE POLICY erase` in its migration."""
    tables = set(
        conn.execute(
            text(
                "SELECT table_name FROM information_schema.columns c JOIN information_schema.tables t "
                "USING (table_schema, table_name) WHERE table_schema = 'public' AND column_name = 'tenant_id' "
                "AND table_type = 'BASE TABLE'"
            )
        ).scalars()
    )
    rows = conn.execute(
        text("SELECT tablename, roles::text, qual, with_check FROM pg_policies WHERE policyname = 'erase'")
    ).all()
    limit = "(tenant_id = app.erase_tenant())"
    assert {t for t, *_ in rows} - {"tenants", "users"} == tables
    assert {r for _, r, *_ in rows} == {"{ti_owner}"}
    assert all(q == c == limit for t, _, q, c in rows if t in tables)
