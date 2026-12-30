"""Row-level security, grants per trust plane, append-only audit (ADR-0003)

Runtime roles own nothing and get only what is listed here. A missing context setting resolves to NULL, which
matches no row, so a forgotten context fails closed.
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT_TABLES = (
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
AUDIT_TABLES = ("audit_events", "platform_audit_events", "identity_audit_events")
# Tables the platform may write while it creates a tenant, and never afterwards.
BOOTSTRAP_TABLES = ("roles", "invitations", "invitation_roles", "usage_counters")

GRANTS = """
GRANT USAGE ON SCHEMA public, app TO ti_auth, ti_app, ti_platform, ti_worker;

-- Identity plane
GRANT SELECT, INSERT, UPDATE ON users TO ti_auth;
GRANT SELECT, INSERT, UPDATE, DELETE ON user_mfa, mfa_recovery_codes TO ti_auth;
GRANT SELECT, INSERT, UPDATE, DELETE ON sessions, refresh_tokens, password_reset_tokens TO ti_auth;
GRANT SELECT ON platform_admins TO ti_auth;
GRANT INSERT ON identity_audit_events, audit_events, outbox_events TO ti_auth;
GRANT SELECT, UPDATE (authz_version, updated_at) ON tenants TO ti_auth;
GRANT SELECT ON subscriptions, roles, invitation_roles TO ti_auth;
GRANT SELECT, INSERT, UPDATE ON usage_counters TO ti_auth;
GRANT SELECT, INSERT, UPDATE (status, updated_at) ON memberships TO ti_auth;
GRANT SELECT, INSERT, DELETE ON membership_roles TO ti_auth;
GRANT SELECT, UPDATE (status, token_hash, accepted_at, updated_at) ON invitations TO ti_auth;

-- Tenant plane. Credentials are not selectable.
GRANT SELECT (id, email, full_name, is_active, mfa_enabled) ON users TO ti_app;
GRANT SELECT, UPDATE (name, contact_email, country_code, base_currency, timezone, authz_version, version, updated_at)
  ON tenants TO ti_app;
GRANT SELECT ON subscriptions, permissions, system_role_permissions TO ti_app;
GRANT SELECT, INSERT, UPDATE ON usage_counters, branches, invitations TO ti_app;
GRANT SELECT, UPDATE (status, updated_at) ON memberships TO ti_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON roles, idempotency_records TO ti_app;
GRANT SELECT, INSERT, DELETE ON role_permissions, membership_roles, invitation_roles TO ti_app;
GRANT SELECT, INSERT ON audit_events TO ti_app;
GRANT INSERT ON outbox_events TO ti_app;

-- Platform plane. tenants.created_at is deliberately not insertable or updatable: the bootstrap policies
-- below rely on it being the creating transaction's own timestamp.
GRANT SELECT, INSERT (id, slug, name, contact_email, status, country_code, base_currency, timezone),
  UPDATE (status, status_reason, updated_at) ON tenants TO ti_platform;
GRANT SELECT, INSERT, UPDATE ON subscriptions TO ti_platform;
GRANT SELECT, INSERT ON usage_counters TO ti_platform;
GRANT INSERT ON roles, invitations, invitation_roles, audit_events, outbox_events TO ti_platform;
GRANT SELECT, INSERT ON platform_audit_events TO ti_platform;
GRANT SELECT ON platform_admins TO ti_platform;
GRANT SELECT (id, email, full_name) ON users TO ti_platform;

-- Worker relay
GRANT SELECT, UPDATE, DELETE ON outbox_events TO ti_worker;
"""


def upgrade() -> None:
    op.execute("CREATE SCHEMA app")
    for name, setting, typ in (
        ("current_tenant_id", "app.tenant_id", "uuid"),
        ("current_user_id", "app.user_id", "uuid"),
        ("current_invitation_hash", "app.invitation_hash", "text"),
    ):
        op.execute(
            f"CREATE FUNCTION app.{name}() RETURNS {typ} LANGUAGE sql STABLE PARALLEL SAFE "
            f"AS $$ SELECT nullif(current_setting('{setting}', true), '')::{typ} $$"
        )
    op.execute(
        "CREATE FUNCTION app.tenant_is_new(t uuid) RETURNS boolean LANGUAGE sql STABLE AS $$ SELECT EXISTS "
        "(SELECT 1 FROM public.tenants WHERE id = t AND created_at = transaction_timestamp()) $$"
    )

    for table in (*TENANT_TABLES, "tenants", "users", "outbox_events"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

    for table in TENANT_TABLES:
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} TO ti_app, ti_auth "
            "USING (tenant_id = app.current_tenant_id()) WITH CHECK (tenant_id = app.current_tenant_id())"
        )

    # tenants and users are global tables with restricted visibility.
    op.execute(
        "CREATE POLICY own_tenant ON tenants TO ti_app, ti_auth "
        "USING (id = app.current_tenant_id()) WITH CHECK (id = app.current_tenant_id())"
    )
    op.execute("CREATE POLICY identity_plane ON users TO ti_auth USING (true) WITH CHECK (true)")
    op.execute(
        "CREATE POLICY fellow_members ON users FOR SELECT TO ti_app USING (EXISTS (SELECT 1 FROM memberships m "
        "WHERE m.user_id = users.id AND m.tenant_id = app.current_tenant_id()))"
    )
    op.execute(
        "CREATE POLICY platform_staff ON users FOR SELECT TO ti_platform "
        "USING (EXISTS (SELECT 1 FROM platform_admins p WHERE p.user_id = users.id))"
    )

    # Before a tenant is chosen, a signed-in user may list their own memberships. The "no tenant context"
    # condition matters: without it, a user's membership of tenant B would appear in tenant A's member list.
    op.execute(
        "CREATE POLICY own_memberships ON memberships FOR SELECT TO ti_auth "
        "USING (app.current_tenant_id() IS NULL AND user_id = app.current_user_id())"
    )
    op.execute(
        "CREATE POLICY tenants_of_user ON tenants FOR SELECT TO ti_auth USING (app.current_tenant_id() IS NULL "
        "AND EXISTS (SELECT 1 FROM memberships m WHERE m.tenant_id = tenants.id "
        "AND m.user_id = app.current_user_id()))"
    )
    # Holding the unguessable token is what authorises reading an invitation before a tenant is known.
    op.execute(
        "CREATE POLICY by_token ON invitations FOR SELECT TO ti_auth "
        "USING (app.current_tenant_id() IS NULL AND token_hash = app.current_invitation_hash())"
    )

    # Platform plane: metadata, plus inserts limited to the transaction that creates the tenant.
    op.execute("CREATE POLICY platform_metadata ON tenants TO ti_platform USING (true) WITH CHECK (true)")
    op.execute(
        "CREATE POLICY platform_metadata ON subscriptions TO ti_platform USING (true) WITH CHECK (true)"
    )
    op.execute("CREATE POLICY platform_read ON usage_counters FOR SELECT TO ti_platform USING (true)")
    for table in BOOTSTRAP_TABLES:
        op.execute(
            f"CREATE POLICY platform_bootstrap ON {table} FOR INSERT TO ti_platform "
            "WITH CHECK (app.tenant_is_new(tenant_id))"
        )
    # Platform actions on a tenant are visible to that tenant and cannot be disguised as a user's.
    op.execute(
        "CREATE POLICY platform_append ON audit_events FOR INSERT TO ti_platform WITH CHECK (actor_type = 'platform')"
    )

    op.execute("CREATE POLICY relay ON outbox_events TO ti_worker USING (true) WITH CHECK (true)")
    op.execute(
        "CREATE POLICY tenant_publish ON outbox_events FOR INSERT TO ti_app "
        "WITH CHECK (tenant_id = app.current_tenant_id())"
    )
    op.execute(
        "CREATE POLICY identity_publish ON outbox_events FOR INSERT TO ti_auth WITH CHECK (tenant_id IS NULL)"
    )
    op.execute(
        "CREATE POLICY platform_publish ON outbox_events FOR INSERT TO ti_platform "
        "WITH CHECK (app.tenant_is_new(tenant_id))"
    )

    op.execute(
        "CREATE FUNCTION app.reject_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
        "RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege'; END $$"
    )
    for table in AUDIT_TABLES:
        op.execute(
            f"CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION app.reject_change()"
        )
        op.execute(
            f"CREATE TRIGGER no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION app.reject_change()"
        )

    op.execute(GRANTS)


def downgrade() -> None:
    raise NotImplementedError("Isolation is not removed by a downgrade. Recreate the development database.")
