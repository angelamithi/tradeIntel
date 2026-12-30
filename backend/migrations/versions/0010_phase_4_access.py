"""Phase 4: row-level security, grants and permissions"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "supplier_contacts",
    "document_sequences",
    "requisitions",
    "requisition_items",
    "purchase_orders",
    "purchase_order_items",
    "purchase_order_events",
    "supplier_payments",
    "goods_receipts",
    "goods_receipt_items",
    "shipments",
    "shipment_items",
    "shipment_events",
    "cost_components",
    "charge_rates",
    "landed_costs",
    "landed_cost_lines",
    "samples",
    "inspections",
    "documents",
    "document_blobs",
)

# What records money, goods or a decision can be added and voided, never rewritten.
GRANTS = """
GRANT SELECT, INSERT, DELETE ON supplier_contacts TO ti_app;
GRANT SELECT, INSERT, UPDATE ON document_sequences, requisitions, purchase_orders, shipments, samples TO ti_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON purchase_order_items, shipment_items TO ti_app;
GRANT SELECT, INSERT ON requisition_items, purchase_order_events, supplier_payments, goods_receipt_items,
  landed_cost_lines, inspections TO ti_app;
GRANT SELECT, INSERT, UPDATE (voided_at, voided_by, void_reason) ON goods_receipts TO ti_app;
GRANT SELECT, INSERT, UPDATE (voided_at, void_reason) ON shipment_events, cost_components TO ti_app;
GRANT SELECT, INSERT, UPDATE (withdrawn_at) ON charge_rates TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, decided_by, decided_at, decision_note) ON landed_costs TO ti_app;
GRANT SELECT, INSERT, DELETE, UPDATE (status, finding, byte_size) ON documents TO ti_app;
GRANT SELECT, INSERT, DELETE ON document_blobs TO ti_app;
"""

PERMISSIONS = [
    ("requisition:create", "Request goods to be bought", False, False),
    ("requisition:approve", "Approve or reject requests of others", False, False),
    ("purchase:read_cost", "View purchase orders, prices, payments and landed costs", False, False),
    ("purchase:manage", "Prepare and change purchase orders", False, False),
    ("purchase:approve", "Approve purchase orders prepared by others", True, False),
    ("purchase:receive", "Record received goods. Shows quantities, not prices", False, False),
    ("purchase:over_receive", "Accept more goods than were ordered", False, False),
    ("payment:record", "Record payments to suppliers", False, False),
    ("shipment:read_all", "View shipments without costs", False, False),
    ("shipment:manage", "Plan shipments and record milestones and costs", False, False),
    ("landed_cost:approve", "Approve landed costs submitted by others", False, False),
    ("customs:manage", "Enter duty, levy and tax rates", False, False),
    ("quality:record", "Record samples and quality checks", False, False),
]
ROLES = {
    "tenant_owner": [
        "customs:manage",
        "landed_cost:approve",
        "payment:record",
        "purchase:approve",
        "purchase:manage",
        "purchase:over_receive",
        "purchase:read_cost",
        "purchase:receive",
        "quality:record",
        "requisition:approve",
        "requisition:create",
        "shipment:manage",
        "shipment:read_all",
    ],
    "tenant_administrator": [
        "customs:manage",
        "landed_cost:approve",
        "payment:record",
        "purchase:approve",
        "purchase:manage",
        "purchase:over_receive",
        "purchase:read_cost",
        "purchase:receive",
        "quality:record",
        "requisition:approve",
        "requisition:create",
        "shipment:manage",
        "shipment:read_all",
    ],
    "procurement_officer": [
        "customs:manage",
        "purchase:manage",
        "purchase:read_cost",
        "purchase:receive",
        "quality:record",
        "requisition:approve",
        "requisition:create",
        "shipment:manage",
        "shipment:read_all",
    ],
    "warehouse_manager": [
        "purchase:over_receive",
        "purchase:receive",
        "quality:record",
        "requisition:create",
        "shipment:read_all",
    ],
    "warehouse_attendant": ["purchase:receive", "shipment:read_all"],
    "sales_representative": ["requisition:create"],
    "accountant": ["landed_cost:approve", "payment:record", "purchase:read_cost", "shipment:read_all"],
    "auditor": ["purchase:read_cost", "shipment:read_all"],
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
