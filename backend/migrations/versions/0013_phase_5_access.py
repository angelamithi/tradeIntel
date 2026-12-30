"""Phase 5: row-level security, grants and permissions"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "warehouses",
    "bins",
    "stock_items",
    "stock_batches",
    "stock_balances",
    "stock_movements",
    "reservations",
    "reservation_lines",
    "stock_adjustments",
    "stock_adjustment_items",
    "transfers",
    "transfer_lines",
    "transfer_items",
    "stocktakes",
    "stocktake_lines",
    "reorder_rules",
)

# The ledger, and what was asked for or decided about, is never rewritten. Even the application cannot do it.
GRANTS = """
GRANT SELECT, INSERT, UPDATE (name, is_active, version, updated_at) ON warehouses TO ti_app;
GRANT SELECT, INSERT, UPDATE (is_active) ON bins TO ti_app;
GRANT SELECT, INSERT, UPDATE (quantity, value) ON stock_items TO ti_app;
GRANT SELECT, INSERT, UPDATE (value_in, cost_status, layer_quantity, layer_value) ON stock_batches TO ti_app;
GRANT SELECT, INSERT, UPDATE (on_hand, reserved) ON stock_balances TO ti_app;
GRANT SELECT, INSERT ON stock_movements, reservation_lines, stock_adjustment_items, transfer_lines TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, close_reason, closed_at) ON reservations TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, decided_by, decided_at, decision_note) ON stock_adjustments TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, sent_by, sent_at, received_by, closed_at, loss_reason) ON transfers TO ti_app;
GRANT SELECT, INSERT, UPDATE (sent, received, lost) ON transfer_items TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, submitted_by, decided_by, decided_at, decision_note) ON stocktakes TO ti_app;
GRANT SELECT, INSERT, UPDATE (expected, counted, counted_by, counted_at) ON stocktake_lines TO ti_app;
GRANT SELECT, INSERT, UPDATE (minimum, target), DELETE ON reorder_rules TO ti_app;
GRANT UPDATE (warehouse_id) ON goods_receipts TO ti_app;
"""

PERMISSIONS = [
    ("warehouse:manage", "Set up warehouses, bins and reorder levels", False, False),
    ("stock:read_all", "View stock and its movements", False, True),
    ("stock:move", "Move goods between bins, and send and receive transfers", False, True),
    ("stock:reserve", "Reserve stock", False, True),
    ("stock:adjust", "Count stock and report damage, losses and finds", False, True),
    ("stock:approve", "Approve counts, adjustments and losses of others", False, True),
]
ROLES = {
    "tenant_owner": [
        "warehouse:manage",
        "stock:read_all",
        "stock:move",
        "stock:reserve",
        "stock:adjust",
        "stock:approve",
    ],
    "tenant_administrator": [
        "warehouse:manage",
        "stock:read_all",
        "stock:move",
        "stock:reserve",
        "stock:adjust",
        "stock:approve",
    ],
    "warehouse_manager": [
        "warehouse:manage",
        "stock:read_all",
        "stock:move",
        "stock:reserve",
        "stock:adjust",
        "stock:approve",
    ],
    "warehouse_attendant": [
        "stock:adjust",
        "stock:move",
        "stock:read_all",
    ],
    "procurement_officer": [
        "stock:read_all",
    ],
    "sales_representative": [
        "stock:read_all",
        "stock:reserve",
    ],
    "accountant": [
        "stock:read_all",
    ],
    "auditor": [
        "stock:read_all",
    ],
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
