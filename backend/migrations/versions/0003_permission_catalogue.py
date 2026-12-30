"""Phase 1 permission catalogue and default role permissions

Data is written out here, not imported, so that this migration never changes meaning. The test
tests/integration/test_catalogue.py checks that the database matches app/security/permissions.py.
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# code, description, privileged, branch_scopable
PERMISSIONS = [
    ("tenant:read_own", "View organisation profile", False, False),
    ("tenant:update", "Edit organisation profile", True, False),
    ("subscription:read_own", "View plan and seat usage", False, False),
    ("branch:read_all", "View branches", False, True),
    ("branch:create", "Create branches", False, False),
    ("branch:update", "Edit and archive branches", False, True),
    ("membership:read_all", "View members and their roles", False, False),
    ("membership:manage", "Suspend, reactivate and remove members", True, False),
    ("invitation:read_all", "View invitations", False, False),
    ("invitation:create", "Invite people", True, False),
    ("invitation:void", "Revoke invitations", True, False),
    ("role:read_all", "View roles and permissions", False, False),
    ("role:manage", "Create, edit and delete custom roles", True, False),
    ("role:assign", "Change which roles a member has", True, False),
    ("audit:read_all", "View the audit trail", False, False),
    ("audit:export", "Export the audit trail", True, False),
]
ALL = [p[0] for p in PERMISSIONS]
STAFF = ["tenant:read_own", "branch:read_all"]
ROLES = {
    "tenant_owner": ALL,
    "tenant_administrator": ALL,
    "field_marketer": STAFF,
    "research_supervisor": [*STAFF, "membership:read_all"],
    "procurement_officer": STAFF,
    "warehouse_manager": STAFF,
    "warehouse_attendant": STAFF,
    "sales_representative": STAFF,
    "accountant": [*STAFF, "subscription:read_own"],
    "auditor": [
        *STAFF,
        "subscription:read_own",
        "membership:read_all",
        "invitation:read_all",
        "role:read_all",
        "audit:read_all",
        "audit:export",
    ],
}


def upgrade() -> None:
    permissions = sa.table(
        "permissions",
        sa.column("code"),
        sa.column("description"),
        sa.column("privileged"),
        sa.column("branch_scopable"),
    )
    op.bulk_insert(
        permissions,
        [
            dict(zip(("code", "description", "privileged", "branch_scopable"), p, strict=True))
            for p in PERMISSIONS
        ],
    )
    op.bulk_insert(
        sa.table("system_role_permissions", sa.column("system_key"), sa.column("permission_code")),
        [{"system_key": key, "permission_code": code} for key, codes in ROLES.items() for code in codes],
    )


def downgrade() -> None:
    op.execute("DELETE FROM system_role_permissions")
    op.execute("DELETE FROM permissions")
