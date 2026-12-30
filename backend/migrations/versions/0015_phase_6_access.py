"""Phase 6: row-level security, grants and permissions"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "price_lists",
    "sales_settings",
    "sales_tax_rates",
    "customer_payments",
    "customer_terms",
    "quotations",
    "prices",
    "product_taxes",
    "quotation_items",
    "sales_orders",
    "deliveries",
    "invoices",
    "sales_order_items",
    "credit_notes",
    "invoice_items",
    "payment_allocations",
    "sales_returns",
    "credit_note_items",
    "delivery_items",
    "sales_allocations",
    "sales_return_items",
)

# Documents and their lines are never rewritten. Of an invoice, only what was settled and the number of the tax
# authority can change; even the application cannot do more.
GRANTS = """
GRANT SELECT, INSERT, UPDATE ON sales_settings, customer_terms TO ti_app;
GRANT SELECT, INSERT, UPDATE (withdrawn_at) ON sales_tax_rates TO ti_app;
GRANT SELECT, INSERT, UPDATE (tax_code), DELETE ON product_taxes TO ti_app;
GRANT SELECT, INSERT, UPDATE (name, is_default, is_active, updated_at) ON price_lists TO ti_app;
GRANT SELECT, INSERT ON prices, sales_returns, sales_return_items, invoice_items, credit_note_items TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, valid_until, note, close_reason, version) ON quotations TO ti_app;
GRANT SELECT, INSERT, DELETE ON quotation_items TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, warehouse_id, customer_reference, deliver_to, note, reasons, credit_released,
    closed_short, changed_by, decided_by, decision_note, confirmed_at, version) ON sales_orders TO ti_app;
GRANT SELECT, INSERT, UPDATE (list_price), DELETE ON sales_order_items TO ti_app;
GRANT SELECT, INSERT, UPDATE (quantity), DELETE ON sales_allocations TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, packed_by, dispatched_by, dispatched_at, carrier, delivered_on,
    received_by_name, delivery_note, cancel_reason) ON deliveries TO ti_app;
GRANT SELECT, INSERT, UPDATE (cost, returned, returned_cost) ON delivery_items TO ti_app;
GRANT SELECT, INSERT, UPDATE (paid, credited, fiscal_reference) ON invoices TO ti_app;
GRANT SELECT, INSERT, UPDATE (number, status, issued_on, fiscal_reference, decided_by, decision_note)
    ON credit_notes TO ti_app;
GRANT SELECT, INSERT, UPDATE (allocated, reversed_at, reversed_by, reversal_reason) ON customer_payments TO ti_app;
GRANT SELECT, INSERT, UPDATE (ended_at) ON payment_allocations TO ti_app;
GRANT UPDATE (customer_id) ON reservations TO ti_app;
"""

PERMISSIONS = [
    ("sale:read", "View quotations, orders, invoices and accounts of customers they can view", False, False),
    ("sale:create", "Prepare quotations and orders", False, False),
    ("sale:approve", "Approve special prices, and orders beyond the credit limit", True, False),
    ("price:manage", "Set selling prices", False, False),
    ("credit:manage", "Set payment terms and credit limits of customers", False, False),
    ("tax:manage", "Enter seller details, document numbers and sales tax rates", True, False),
    ("delivery:manage", "Pick, pack and dispatch goods and take them back", False, True),
    ("invoice:issue", "Issue invoices and request credit notes", False, False),
    ("credit_note:approve", "Approve credit notes requested by others", True, False),
    ("receivable:record", "Record and reverse payments of customers", False, False),
]
ROLES = {
    "tenant_owner": [
        "sale:read",
        "sale:create",
        "sale:approve",
        "price:manage",
        "credit:manage",
        "tax:manage",
        "delivery:manage",
        "invoice:issue",
        "credit_note:approve",
        "receivable:record",
    ],
    "tenant_administrator": [
        "sale:read",
        "sale:create",
        "sale:approve",
        "price:manage",
        "credit:manage",
        "tax:manage",
        "delivery:manage",
        "invoice:issue",
        "credit_note:approve",
        "receivable:record",
    ],
    "warehouse_manager": ["delivery:manage"],
    "warehouse_attendant": ["delivery:manage"],
    "sales_representative": ["sale:read", "sale:create"],
    "accountant": [
        "sale:read",
        "price:manage",
        "credit:manage",
        "tax:manage",
        "invoice:issue",
        "credit_note:approve",
        "receivable:record",
    ],
    "auditor": ["sale:read"],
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
