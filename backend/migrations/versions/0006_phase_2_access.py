"""Phase 2: row-level security, grants, standard units and permissions"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "categories",
    "attribute_definitions",
    "brands",
    "products",
    "variants",
    "barcodes",
    "unit_conversions",
    "exchange_rates",
    "customers",
    "contacts",
    "assignments",
    "followups",
    "surveys",
    "observations",
    "approval_events",
    "attachments",
    "attachment_blobs",
    "retention_policies",
)

GRANTS = """
GRANT SELECT ON units TO ti_app;
GRANT SELECT, INSERT, UPDATE ON categories, brands, products, variants TO ti_app;
GRANT SELECT, INSERT, DELETE ON attribute_definitions, barcodes, unit_conversions TO ti_app;
GRANT SELECT, INSERT ON exchange_rates, approval_events TO ti_app;
GRANT SELECT, INSERT, UPDATE ON customers, assignments, followups, surveys, retention_policies TO ti_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON contacts TO ti_app;
-- Prices are history. The application can mark a row as superseded but cannot change what was recorded.
GRANT SELECT, INSERT, UPDATE (superseded_at, updated_at) ON observations TO ti_app;
GRANT SELECT, INSERT, DELETE ON attachments, attachment_blobs TO ti_app;
"""

# code, name, dimension, factor to the base unit of the dimension
UNITS = [
    ("piece", "Piece", "count", "1"),
    ("pair", "Pair", "count", "2"),
    ("dozen", "Dozen", "count", "12"),
    ("g", "Gram", "mass", "0.001"),
    ("kg", "Kilogram", "mass", "1"),
    ("tonne", "Tonne", "mass", "1000"),
    ("mm", "Millimetre", "length", "0.001"),
    ("cm", "Centimetre", "length", "0.01"),
    ("m", "Metre", "length", "1"),
    ("ml", "Millilitre", "volume", "0.001"),
    ("l", "Litre", "volume", "1"),
    ("m2", "Square metre", "area", "1"),
    ("pack", "Pack", "packaging", None),
    ("box", "Box", "packaging", None),
    ("carton", "Carton", "packaging", None),
    ("roll", "Roll", "packaging", None),
    ("bale", "Bale", "packaging", None),
    ("bag", "Bag", "packaging", None),
    ("bundle", "Bundle", "packaging", None),
    ("pallet", "Pallet", "packaging", None),
]

PERMISSIONS = [
    ("catalogue:read_all", "View products and categories", False, False),
    ("catalogue:manage", "Edit products, categories and exchange rates", False, False),
    ("customer:read_own", "View assigned customers and those they added", False, False),
    ("customer:read_all", "View all customers", False, True),
    ("customer:create", "Add customers", False, False),
    ("customer:update", "Edit customers they can view", False, False),
    ("assignment:read_all", "View who looks after which customers", False, False),
    ("assignment:manage", "Assign customers and areas to marketers", False, False),
    ("survey:create", "Record market surveys", False, False),
    ("survey:read_own", "View their own surveys", False, False),
    ("survey:read_all", "View all surveys and prices", False, True),
    ("survey:approve", "Approve or reject surveys of others", False, True),
    ("privacy:manage", "Set retention periods and erase contact details", True, False),
]
ROLES = {
    "tenant_owner": [
        "assignment:manage",
        "assignment:read_all",
        "catalogue:manage",
        "catalogue:read_all",
        "customer:create",
        "customer:read_all",
        "customer:read_own",
        "customer:update",
        "privacy:manage",
        "survey:approve",
        "survey:create",
        "survey:read_all",
        "survey:read_own",
    ],
    "tenant_administrator": [
        "assignment:manage",
        "assignment:read_all",
        "catalogue:manage",
        "catalogue:read_all",
        "customer:create",
        "customer:read_all",
        "customer:read_own",
        "customer:update",
        "privacy:manage",
        "survey:approve",
        "survey:create",
        "survey:read_all",
        "survey:read_own",
    ],
    "field_marketer": [
        "catalogue:read_all",
        "customer:create",
        "customer:read_own",
        "customer:update",
        "survey:create",
        "survey:read_own",
    ],
    "research_supervisor": [
        "assignment:manage",
        "assignment:read_all",
        "catalogue:manage",
        "catalogue:read_all",
        "customer:create",
        "customer:read_all",
        "customer:read_own",
        "customer:update",
        "survey:approve",
        "survey:create",
        "survey:read_all",
        "survey:read_own",
    ],
    "procurement_officer": ["catalogue:manage", "catalogue:read_all", "survey:read_all"],
    "warehouse_manager": ["catalogue:manage", "catalogue:read_all"],
    "warehouse_attendant": ["catalogue:read_all"],
    "sales_representative": ["catalogue:read_all", "customer:create", "customer:read_own", "customer:update"],
    "accountant": ["catalogue:read_all", "customer:read_all"],
    "auditor": ["assignment:read_all", "catalogue:read_all", "customer:read_all", "survey:read_all"],
}


def upgrade() -> None:
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} TO ti_app "
            "USING (tenant_id = app.current_tenant_id()) WITH CHECK (tenant_id = app.current_tenant_id())"
        )
    # Photos are JPEG already, so compressing them again only costs time.
    op.execute(
        "ALTER TABLE attachment_blobs ALTER COLUMN content SET STORAGE EXTERNAL, "
        "ALTER COLUMN thumbnail SET STORAGE EXTERNAL"
    )
    op.execute(
        "CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON approval_events "
        "FOR EACH ROW EXECUTE FUNCTION app.reject_change()"
    )
    op.execute(GRANTS)

    columns = ("code", "name", "dimension", "factor")
    op.bulk_insert(
        sa.table(
            "units",
            sa.column("code"),
            sa.column("name"),
            sa.column("dimension"),
            sa.column("factor", sa.Numeric),
        ),
        [dict(zip(columns, u, strict=True)) for u in UNITS],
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
