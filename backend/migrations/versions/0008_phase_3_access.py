"""Phase 3: row-level security, grants, permissions and the AI switch"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "suppliers",
    "supplier_quotes",
    "scoring_setups",
    "product_ratings",
    "opportunity_snapshots",
    "ai_settings",
    "ai_usage",
    "ai_requests",
)

GRANTS = """
GRANT SELECT, INSERT, UPDATE ON suppliers, product_ratings, ai_settings, ai_usage TO ti_app;
-- An offer is history: it can be withdrawn, not rewritten.
GRANT SELECT, INSERT, UPDATE (withdrawn_at, updated_at) ON supplier_quotes TO ti_app;
GRANT SELECT, INSERT ON scoring_setups, opportunity_snapshots TO ti_app;
GRANT SELECT, INSERT, DELETE,
  UPDATE (status, failure, result, trace, tokens, started_at, finished_at) ON ai_requests TO ti_app;
GRANT SELECT ON platform_switches TO ti_app;
GRANT SELECT, UPDATE ON platform_switches TO ti_platform;
"""

PERMISSIONS = [
    ("supplier:read_cost", "View suppliers, their quotes and costs", False, False),
    ("supplier:manage", "Add suppliers and quotes", False, False),
    ("opportunity:read_all", "View product opportunities with costs and margins", False, False),
    ("opportunity:manage", "Change weights, assumptions and ratings", False, False),
    ("opportunity:export", "Export the ranking", False, False),
    ("ai:use", "Ask the assistant. It sees only what the person may see", False, False),
    ("ai:manage", "Turn the assistant on and limit its use", True, False),
]
ROLES = {
    "tenant_owner": [
        "ai:manage",
        "ai:use",
        "opportunity:export",
        "opportunity:manage",
        "opportunity:read_all",
        "supplier:manage",
        "supplier:read_cost",
    ],
    "tenant_administrator": [
        "ai:manage",
        "ai:use",
        "opportunity:export",
        "opportunity:manage",
        "opportunity:read_all",
        "supplier:manage",
        "supplier:read_cost",
    ],
    "research_supervisor": ["ai:use"],
    "procurement_officer": [
        "ai:use",
        "opportunity:export",
        "opportunity:manage",
        "opportunity:read_all",
        "supplier:manage",
        "supplier:read_cost",
    ],
    "accountant": ["ai:use", "opportunity:read_all", "supplier:read_cost"],
    "auditor": ["opportunity:read_all", "supplier:read_cost"],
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
    op.execute("INSERT INTO platform_switches (name, enabled, reason) VALUES ('ai', true, 'Initial state')")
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
