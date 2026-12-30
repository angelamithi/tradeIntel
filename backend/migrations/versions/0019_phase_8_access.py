"""Phase 8: row-level security, grants, permissions, switches, and what erasing an organisation may touch"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "charges",
    "closures",
    "export_chunks",
    "privacy_notices",
    "privacy_requests",
    "processing_activities",
    "support_access",
    "tenant_exports",
)

GRANTS = """
GRANT SELECT ON plans, charges TO ti_app;
GRANT SELECT, INSERT (tenant_id, status, reason, requested_by, requested_at, closes_at, erase_after),
    UPDATE (status, reason, requested_by, requested_at, closes_at, erase_after) ON closures TO ti_app;
GRANT SELECT, UPDATE (status, areas, decided_by, decided_at, expires_at, ended_at) ON support_access TO ti_app;
GRANT SELECT, INSERT ON privacy_notices TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, person, contact, details, identity_note, outcome, closed_by, closed_at)
    ON privacy_requests TO ti_app;
GRANT SELECT, INSERT, UPDATE ON processing_activities TO ti_app;
GRANT SELECT, INSERT,
    UPDATE (status, started_at, finished_at, expires_at, tables, rows, byte_size, sha256, problem)
    ON tenant_exports TO ti_app;
GRANT SELECT, INSERT, DELETE ON export_chunks TO ti_app;
-- To write it again with a new key, see `app.cli reencrypt-secrets`. An organisation can replace it anyway.
GRANT UPDATE (secret) ON payment_connections TO ti_app;

GRANT SELECT, INSERT, UPDATE ON plans, closures TO ti_platform;
GRANT SELECT, INSERT, UPDATE (status, paid_on, reference) ON charges TO ti_platform;
GRANT SELECT, INSERT, UPDATE (ends_at) ON announcements TO ti_platform;
GRANT SELECT, INSERT, UPDATE (status, ended_at) ON support_access TO ti_platform;
GRANT SELECT ON system_checks TO ti_platform;
GRANT UPDATE (authz_version) ON tenants TO ti_platform;
GRANT SELECT (tenant_id, month, tokens) ON ai_usage TO ti_platform;
GRANT SELECT (id, event_type, status, attempts, available_at, last_error, created_at),
    UPDATE (status, attempts, available_at) ON outbox_events TO ti_platform;

GRANT SELECT ON announcements, support_access TO ti_auth;
GRANT SELECT, INSERT, UPDATE ON system_checks TO ti_worker;
"""

POLICIES = """
-- An organisation can ask to be closed and change its mind. Only the platform closes it.
CREATE POLICY only_asks ON closures AS RESTRICTIVE FOR ALL TO ti_app
    USING (true) WITH CHECK (status IN ('requested', 'withdrawn'));
CREATE POLICY platform_manages ON closures TO ti_platform USING (true) WITH CHECK (true);
CREATE POLICY platform_manages ON charges TO ti_platform USING (true) WITH CHECK (true);

-- The platform can ask and give back. It can never let itself in, whatever its code does.
CREATE POLICY platform_reads ON support_access FOR SELECT TO ti_platform USING (true);
CREATE POLICY platform_asks ON support_access FOR INSERT TO ti_platform WITH CHECK (status = 'requested');
CREATE POLICY platform_ends ON support_access FOR UPDATE TO ti_platform USING (true) WITH CHECK (status = 'ended');
CREATE POLICY own_access ON support_access FOR SELECT TO ti_auth
    USING (app.current_tenant_id() IS NULL AND user_id = app.current_user_id());
CREATE POLICY tenants_of_support ON tenants FOR SELECT TO ti_auth USING (app.current_tenant_id() IS NULL
    AND EXISTS (SELECT 1 FROM support_access s WHERE s.tenant_id = tenants.id
                AND s.user_id = app.current_user_id() AND s.status = 'approved' AND s.expires_at > now()));

CREATE POLICY platform_counts ON ai_usage FOR SELECT TO ti_platform USING (true);
CREATE POLICY platform_watches ON outbox_events FOR SELECT TO ti_platform USING (true);
CREATE POLICY platform_retries ON outbox_events FOR UPDATE TO ti_platform
    USING (status = 'dead') WITH CHECK (status = 'pending');
ALTER POLICY platform_publish ON outbox_events WITH CHECK (
    app.tenant_is_new(tenant_id) OR event_type IN ('owner_invitation.renew', 'support.requested'));

-- Erasing. Only the owner of the tables, only from the command line, and only the organisation that it named.
CREATE FUNCTION app.erase_tenant() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
    AS $$ SELECT nullif(current_setting('app.erase_tenant', true), '')::uuid $$;
CREATE FUNCTION app.erase_user() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
    AS $$ SELECT nullif(current_setting('app.erase_user', true), '')::uuid $$;
CREATE POLICY erase_finds ON tenants FOR SELECT TO ti_owner
    USING (slug = nullif(current_setting('app.erase_slug', true), ''));
CREATE POLICY erase ON tenants TO ti_owner USING (id = app.erase_tenant()) WITH CHECK (id = app.erase_tenant());
CREATE POLICY erase ON users TO ti_owner USING (id = app.erase_user()) WITH CHECK (id = app.erase_user());
-- Whether a person also works elsewhere.
CREATE POLICY erase_looks ON memberships FOR SELECT TO ti_owner USING (user_id = app.erase_user());

CREATE OR REPLACE FUNCTION app.reject_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF TG_OP = 'DELETE' AND TG_LEVEL = 'ROW' AND current_user = 'ti_owner'
       AND (to_jsonb(OLD)->>'tenant_id')::uuid = app.erase_tenant() THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END $$;
"""

PERMISSIONS = [
    ("support:approve", "Let TradeIntel support look at chosen parts for some hours", True, False),
    ("tenant:export", "Take a copy of all records of the organisation", True, False),
    ("tenant:close", "Ask for the organisation to be closed and erased", True, False),
]
ROLES = {
    "tenant_owner": ["support:approve", "tenant:export", "tenant:close"],
    "tenant_administrator": ["support:approve", "tenant:export"],
}


def upgrade() -> None:
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} TO ti_app "
            "USING (tenant_id = app.current_tenant_id()) WITH CHECK (tenant_id = app.current_tenant_id())"
        )
    op.execute(GRANTS)
    op.execute(POLICIES)
    # Every table with a tenant. A later table needs the same line in its own migration, a test asks for it.
    op.execute(
        "DO $$ DECLARE t text; BEGIN FOR t IN SELECT c.relname FROM pg_class c JOIN pg_attribute a "
        "ON a.attrelid = c.oid AND a.attname = 'tenant_id' AND NOT a.attisdropped "
        "WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace AND c.relrowsecurity LOOP "
        "EXECUTE format('CREATE POLICY erase ON %I TO ti_owner USING (tenant_id = app.erase_tenant()) "
        "WITH CHECK (tenant_id = app.erase_tenant())', t); END LOOP; END $$"
    )
    op.execute(
        "INSERT INTO platform_switches (name, enabled, reason) VALUES ('exports', true, 'Initial state'), "
        "('fiscal', true, 'Initial state'), ('payments', true, 'Initial state')"
    )
    columns = ("code", "description", "privileged", "branch_scopable")
    op.bulk_insert(
        sa.table("permissions", *(sa.column(c) for c in columns)),
        [dict(zip(columns, p, strict=True)) for p in PERMISSIONS],
    )
    op.bulk_insert(
        sa.table("system_role_permissions", sa.column("system_key"), sa.column("permission_code")),
        [{"system_key": key, "permission_code": code} for key, codes in ROLES.items() for code in codes],
    )


def downgrade() -> None:
    raise NotImplementedError("Isolation is not removed by a downgrade. Recreate the development database.")
