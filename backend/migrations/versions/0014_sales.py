"""sales"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "price_lists",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("includes_tax", sa.Boolean(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_price_lists_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_lists")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_price_lists_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_price_lists_tenant_id_name")),
    )
    op.create_index(
        "uq_price_lists_default",
        "price_lists",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.create_table(
        "sales_settings",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("legal_name", sa.String(), nullable=False),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("tax_pin", sa.String(), nullable=False),
        sa.Column("phone", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("payment_details", sa.String(), nullable=False),
        sa.Column("footer", sa.String(), nullable=False),
        sa.Column("charges_tax", sa.Boolean(), nullable=False),
        sa.Column("default_tax_code", sa.String(), nullable=True),
        sa.Column("max_discount_percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("quote_days", sa.Integer(), nullable=False),
        sa.Column("invoice_prefix", sa.String(), nullable=False),
        sa.Column("credit_prefix", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "invoice_prefix ~ '^[A-Z0-9]{1,8}$' AND credit_prefix ~ '^[A-Z0-9]{1,8}$' AND invoice_prefix <> credit_prefix",
            name=op.f("ck_sales_settings_prefixes"),
        ),
        sa.CheckConstraint("max_discount_percent BETWEEN 0 AND 100", name=op.f("ck_sales_settings_discount")),
        sa.CheckConstraint("quote_days BETWEEN 1 AND 365", name=op.f("ck_sales_settings_quote_days")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_sales_settings_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_sales_settings")),
    )
    op.create_table(
        "sales_tax_rates",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("code ~ '^[A-Z0-9]{1,10}$'", name=op.f("ck_sales_tax_rates_code")),
        sa.CheckConstraint("percent BETWEEN 0 AND 100", name=op.f("ck_sales_tax_rates_percent")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_sales_tax_rates_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_sales_tax_rates_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_tax_rates")),
    )
    op.create_index(
        "ix_sales_tax_rates_code", "sales_tax_rates", ["tenant_id", "code", "effective_from"], unique=False
    )
    op.create_table(
        "customer_payments",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column(
            "allocated", sa.Numeric(precision=18, scale=2), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("reference", sa.String(), nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_by", sa.Uuid(), nullable=True),
        sa.Column("reversal_reason", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("method = 'cash' OR reference <> ''", name=op.f("ck_customer_payments_reference")),
        sa.CheckConstraint(
            "method IN ('cash', 'mpesa', 'bank', 'cheque', 'other')", name=op.f("ck_customer_payments_method")
        ),
        sa.CheckConstraint(
            "amount > 0 AND allocated BETWEEN 0 AND amount", name=op.f("ck_customer_payments_amount")
        ),
        sa.CheckConstraint(
            "reversed_at IS NULL OR allocated = 0", name=op.f("ck_customer_payments_reversed")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_customer_payments_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["reversed_by"], ["users.id"], name=op.f("fk_customer_payments_reversed_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_customer_payments_tenant_id_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_customer_payments_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_payments")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_customer_payments_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_customer_payments_tenant_id_number")),
    )
    op.create_index(
        "ix_customer_payments_customer", "customer_payments", ["tenant_id", "customer_id"], unique=False
    )
    op.create_index(
        "ix_customer_payments_page", "customer_payments", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_index(
        "uq_customer_payments_reference",
        "customer_payments",
        ["tenant_id", "method", sa.literal_column("upper(reference)")],
        unique=True,
        postgresql_where=sa.text("reversed_at IS NULL AND reference <> ''"),
    )
    op.create_table(
        "customer_terms",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("billing_name", sa.String(), nullable=False),
        sa.Column("tax_pin", sa.String(), nullable=False),
        sa.Column("billing_address", sa.String(), nullable=False),
        sa.Column("price_list_id", sa.Uuid(), nullable=True),
        sa.Column("payment_days", sa.Integer(), nullable=False),
        sa.Column("credit_limit", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("on_hold", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "payment_days BETWEEN 0 AND 365 AND credit_limit >= 0", name=op.f("ck_customer_terms_terms")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_customer_terms_tenant_id_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "price_list_id"],
            ["price_lists.tenant_id", "price_lists.id"],
            name=op.f("fk_customer_terms_tenant_id_price_list_id_price_lists"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_customer_terms_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", "customer_id", name=op.f("pk_customer_terms")),
    )
    op.create_table(
        "quotations",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("includes_tax", sa.Boolean(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=False),
        sa.Column("note", sa.String(), nullable=False),
        sa.Column("close_reason", sa.String(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'sent', 'ordered', 'declined', 'cancelled')",
            name=op.f("ck_quotations_status"),
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_quotations_created_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_quotations_tenant_id_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_quotations_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quotations")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_quotations_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_quotations_tenant_id_number")),
    )
    op.create_index("ix_quotations_customer", "quotations", ["tenant_id", "customer_id"], unique=False)
    op.create_index("ix_quotations_page", "quotations", ["tenant_id", "created_at", "id"], unique=False)
    op.create_table(
        "prices",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("price_list_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("unit_code", sa.String(), nullable=False),
        sa.Column("units_per_pack", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("price >= 0 AND units_per_pack > 0", name=op.f("ck_prices_positive")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_prices_created_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "price_list_id"],
            ["price_lists.tenant_id", "price_lists.id"],
            name=op.f("fk_prices_tenant_id_price_list_id_price_lists"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_prices_tenant_id_variant_id_variants"),
        ),
        sa.ForeignKeyConstraint(["unit_code"], ["units.code"], name=op.f("fk_prices_unit_code_units")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_prices")),
    )
    op.create_index(
        "ix_prices_lookup",
        "prices",
        ["tenant_id", "price_list_id", "variant_id", "unit_code", "effective_from"],
        unique=False,
    )
    op.create_table(
        "product_taxes",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("tax_code", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_product_taxes_tenant_id_variant_id_variants"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_product_taxes_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", "variant_id", name=op.f("pk_product_taxes")),
    )
    op.create_table(
        "quotation_items",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("quotation_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("unit_code", sa.String(), nullable=False),
        sa.Column("units_per_pack", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("list_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("discount_percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("tax_code", sa.String(), nullable=True),
        sa.Column("tax_percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.CheckConstraint(
            "quantity > 0 AND units_per_pack > 0 AND unit_price >= 0 AND discount_percent BETWEEN 0 AND 100",
            name=op.f("ck_quotation_items_line"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "quotation_id"],
            ["quotations.tenant_id", "quotations.id"],
            name=op.f("fk_quotation_items_tenant_id_quotation_id_quotations"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_quotation_items_tenant_id_variant_id_variants"),
        ),
        sa.ForeignKeyConstraint(
            ["unit_code"], ["units.code"], name=op.f("fk_quotation_items_unit_code_units")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quotation_items")),
    )
    op.create_index(
        "ix_quotation_items_quotation", "quotation_items", ["tenant_id", "quotation_id"], unique=False
    )
    op.create_table(
        "sales_orders",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("quotation_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("includes_tax", sa.Boolean(), nullable=False),
        sa.Column("payment_days", sa.Integer(), nullable=False),
        sa.Column("customer_reference", sa.String(), nullable=False),
        sa.Column("deliver_to", sa.String(), nullable=False),
        sa.Column("note", sa.String(), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("credit_released", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("closed_short", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("changed_by", sa.Uuid(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'confirmed', 'completed', 'cancelled')",
            name=op.f("ck_sales_orders_status"),
        ),
        sa.ForeignKeyConstraint(["changed_by"], ["users.id"], name=op.f("fk_sales_orders_changed_by_users")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_sales_orders_created_by_users")),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], name=op.f("fk_sales_orders_decided_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_sales_orders_tenant_id_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "quotation_id"],
            ["quotations.tenant_id", "quotations.id"],
            name=op.f("fk_sales_orders_tenant_id_quotation_id_quotations"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=op.f("fk_sales_orders_tenant_id_warehouse_id_warehouses"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_sales_orders_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_orders")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_sales_orders_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_sales_orders_tenant_id_number")),
    )
    op.create_index("ix_sales_orders_customer", "sales_orders", ["tenant_id", "customer_id"], unique=False)
    op.create_index(
        "ix_sales_orders_open",
        "sales_orders",
        ["tenant_id", "warehouse_id"],
        unique=False,
        postgresql_where=sa.text("status = 'confirmed'"),
    )
    op.create_index("ix_sales_orders_page", "sales_orders", ["tenant_id", "created_at", "id"], unique=False)
    op.create_index("ix_sales_orders_quotation", "sales_orders", ["tenant_id", "quotation_id"], unique=False)
    op.create_table(
        "deliveries",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("packed_by", sa.Uuid(), nullable=True),
        sa.Column("dispatched_by", sa.Uuid(), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("carrier", sa.String(), nullable=True),
        sa.Column("delivered_on", sa.Date(), nullable=True),
        sa.Column("received_by_name", sa.String(), nullable=True),
        sa.Column("delivery_note", sa.String(), nullable=True),
        sa.Column("cancel_reason", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('picking', 'packed', 'dispatched', 'delivered', 'cancelled')",
            name=op.f("ck_deliveries_status"),
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_deliveries_created_by_users")),
        sa.ForeignKeyConstraint(
            ["dispatched_by"], ["users.id"], name=op.f("fk_deliveries_dispatched_by_users")
        ),
        sa.ForeignKeyConstraint(["packed_by"], ["users.id"], name=op.f("fk_deliveries_packed_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["sales_orders.tenant_id", "sales_orders.id"],
            name=op.f("fk_deliveries_tenant_id_order_id_sales_orders"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=op.f("fk_deliveries_tenant_id_warehouse_id_warehouses"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_deliveries_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_deliveries")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_deliveries_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_deliveries_tenant_id_number")),
    )
    op.create_index("ix_deliveries_order", "deliveries", ["tenant_id", "order_id"], unique=False)
    op.create_index("ix_deliveries_page", "deliveries", ["tenant_id", "created_at", "id"], unique=False)
    op.create_table(
        "invoices",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("seller", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("buyer", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("includes_tax", sa.Boolean(), nullable=False),
        sa.Column("net", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("tax", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("total", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("paid", sa.Numeric(precision=18, scale=2), server_default=sa.text("0"), nullable=False),
        sa.Column("credited", sa.Numeric(precision=18, scale=2), server_default=sa.text("0"), nullable=False),
        sa.Column("fiscal_reference", sa.String(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "paid >= 0 AND credited >= 0 AND paid + credited <= total", name=op.f("ck_invoices_settled")
        ),
        sa.CheckConstraint("total = net + tax AND net >= 0 AND tax >= 0", name=op.f("ck_invoices_total")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_invoices_created_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_invoices_tenant_id_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["sales_orders.tenant_id", "sales_orders.id"],
            name=op.f("fk_invoices_tenant_id_order_id_sales_orders"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_invoices_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoices")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_invoices_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_invoices_tenant_id_number")),
    )
    op.create_index(
        "ix_invoices_customer", "invoices", ["tenant_id", "customer_id", "issued_on"], unique=False
    )
    op.create_index("ix_invoices_issued", "invoices", ["tenant_id", "issued_on"], unique=False)
    op.create_index(
        "ix_invoices_open",
        "invoices",
        ["tenant_id", "due_on"],
        unique=False,
        postgresql_where=sa.text("paid + credited < total"),
    )
    op.create_index("ix_invoices_order", "invoices", ["tenant_id", "order_id"], unique=False)
    op.create_index("ix_invoices_page", "invoices", ["tenant_id", "created_at", "id"], unique=False)
    op.create_index("uq_invoices_fiscal", "invoices", ["tenant_id", "fiscal_reference"], unique=True)
    op.create_table(
        "sales_order_items",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("unit_code", sa.String(), nullable=False),
        sa.Column("units_per_pack", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("list_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("discount_percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("tax_code", sa.String(), nullable=True),
        sa.Column("tax_percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.CheckConstraint(
            "quantity > 0 AND units_per_pack > 0 AND unit_price >= 0 AND discount_percent BETWEEN 0 AND 100",
            name=op.f("ck_sales_order_items_line"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["sales_orders.tenant_id", "sales_orders.id"],
            name=op.f("fk_sales_order_items_tenant_id_order_id_sales_orders"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_sales_order_items_tenant_id_variant_id_variants"),
        ),
        sa.ForeignKeyConstraint(
            ["unit_code"], ["units.code"], name=op.f("fk_sales_order_items_unit_code_units")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_order_items")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_sales_order_items_tenant_id_id")),
    )
    op.create_index(
        "ix_sales_order_items_order", "sales_order_items", ["tenant_id", "order_id"], unique=False
    )
    op.create_table(
        "credit_notes",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=True),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("net", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("tax", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("total", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("fiscal_reference", sa.String(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("(number IS NOT NULL) = (status = 'issued')", name=op.f("ck_credit_notes_number")),
        sa.CheckConstraint(
            "status IN ('submitted', 'issued', 'rejected')", name=op.f("ck_credit_notes_status")
        ),
        sa.CheckConstraint("total = net + tax AND total > 0", name=op.f("ck_credit_notes_total")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_credit_notes_created_by_users")),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], name=op.f("fk_credit_notes_decided_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_credit_notes_tenant_id_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name=op.f("fk_credit_notes_tenant_id_invoice_id_invoices"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_credit_notes_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credit_notes")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_credit_notes_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_credit_notes_tenant_id_number")),
    )
    op.create_index("ix_credit_notes_customer", "credit_notes", ["tenant_id", "customer_id"], unique=False)
    op.create_index("ix_credit_notes_invoice", "credit_notes", ["tenant_id", "invoice_id"], unique=False)
    op.create_index("ix_credit_notes_page", "credit_notes", ["tenant_id", "created_at", "id"], unique=False)
    op.create_index("uq_credit_notes_fiscal", "credit_notes", ["tenant_id", "fiscal_reference"], unique=True)
    op.create_table(
        "invoice_items",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("order_item_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("unit_code", sa.String(), nullable=False),
        sa.Column("units_per_pack", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("discount_percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("tax_code", sa.String(), nullable=True),
        sa.Column("tax_percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("net", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("tax", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("cost", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_invoice_items_quantity")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name=op.f("fk_invoice_items_tenant_id_invoice_id_invoices"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_item_id"],
            ["sales_order_items.tenant_id", "sales_order_items.id"],
            name=op.f("fk_invoice_items_tenant_id_order_item_id_sales_order_items"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_invoice_items_tenant_id_variant_id_variants"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_items")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_invoice_items_tenant_id_id")),
    )
    op.create_index("ix_invoice_items_invoice", "invoice_items", ["tenant_id", "invoice_id"], unique=False)
    op.create_index(
        "ix_invoice_items_order_item", "invoice_items", ["tenant_id", "order_item_id"], unique=False
    )
    op.create_table(
        "payment_allocations",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payment_allocations_amount")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_payment_allocations_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name=op.f("fk_payment_allocations_tenant_id_invoice_id_invoices"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["customer_payments.tenant_id", "customer_payments.id"],
            name=op.f("fk_payment_allocations_tenant_id_payment_id_customer_payments"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_allocations")),
    )
    op.create_index(
        "ix_payment_allocations_invoice", "payment_allocations", ["tenant_id", "invoice_id"], unique=False
    )
    op.create_index(
        "ix_payment_allocations_payment", "payment_allocations", ["tenant_id", "payment_id"], unique=False
    )
    op.create_table(
        "sales_returns",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_sales_returns_created_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "delivery_id"],
            ["deliveries.tenant_id", "deliveries.id"],
            name=op.f("fk_sales_returns_tenant_id_delivery_id_deliveries"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_sales_returns_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_returns")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_sales_returns_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_sales_returns_tenant_id_number")),
    )
    op.create_index("ix_sales_returns_delivery", "sales_returns", ["tenant_id", "delivery_id"], unique=False)
    op.create_index("ix_sales_returns_page", "sales_returns", ["tenant_id", "created_at", "id"], unique=False)
    op.create_table(
        "credit_note_items",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("credit_note_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_item_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("net", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("tax", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "quantity >= 0 AND net >= 0 AND tax >= 0", name=op.f("ck_credit_note_items_positive")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "credit_note_id"],
            ["credit_notes.tenant_id", "credit_notes.id"],
            name=op.f("fk_credit_note_items_tenant_id_credit_note_id_credit_notes"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "invoice_item_id"],
            ["invoice_items.tenant_id", "invoice_items.id"],
            name=op.f("fk_credit_note_items_tenant_id_invoice_item_id_invoice_items"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credit_note_items")),
    )
    op.create_index(
        "ix_credit_note_items_invoice_item",
        "credit_note_items",
        ["tenant_id", "invoice_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_credit_note_items_note", "credit_note_items", ["tenant_id", "credit_note_id"], unique=False
    )
    op.create_table(
        "delivery_items",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("order_item_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("bin_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("cost", sa.Numeric(precision=18, scale=2), server_default=sa.text("0"), nullable=False),
        sa.Column("returned", sa.Numeric(precision=18, scale=6), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "returned_cost", sa.Numeric(precision=18, scale=2), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "cost >= returned_cost AND returned_cost >= 0", name=op.f("ck_delivery_items_cost")
        ),
        sa.CheckConstraint(
            "quantity > 0 AND returned BETWEEN 0 AND quantity", name=op.f("ck_delivery_items_quantity")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id", "bin_id"],
            ["stock_balances.tenant_id", "stock_balances.batch_id", "stock_balances.bin_id"],
            name=op.f("fk_delivery_items_tenant_id_batch_id_bin_id_stock_balances"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "delivery_id"],
            ["deliveries.tenant_id", "deliveries.id"],
            name=op.f("fk_delivery_items_tenant_id_delivery_id_deliveries"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_item_id"],
            ["sales_order_items.tenant_id", "sales_order_items.id"],
            name=op.f("fk_delivery_items_tenant_id_order_item_id_sales_order_items"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_delivery_items")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_delivery_items_tenant_id_id")),
    )
    op.create_index(
        "ix_delivery_items_balance", "delivery_items", ["tenant_id", "batch_id", "bin_id"], unique=False
    )
    op.create_index(
        "ix_delivery_items_delivery", "delivery_items", ["tenant_id", "delivery_id"], unique=False
    )
    op.create_index(
        "ix_delivery_items_order_item", "delivery_items", ["tenant_id", "order_item_id"], unique=False
    )
    op.create_table(
        "sales_allocations",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("order_item_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("bin_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_sales_allocations_quantity")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id", "bin_id"],
            ["stock_balances.tenant_id", "stock_balances.batch_id", "stock_balances.bin_id"],
            name=op.f("fk_sales_allocations_tenant_id_batch_id_bin_id_stock_balances"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_item_id"],
            ["sales_order_items.tenant_id", "sales_order_items.id"],
            name=op.f("fk_sales_allocations_tenant_id_order_item_id_sales_order_items"),
        ),
        sa.PrimaryKeyConstraint(
            "tenant_id", "order_item_id", "batch_id", "bin_id", name=op.f("pk_sales_allocations")
        ),
    )
    op.create_index(
        "ix_sales_allocations_balance", "sales_allocations", ["tenant_id", "batch_id", "bin_id"], unique=False
    )
    op.create_table(
        "sales_return_items",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("return_id", sa.Uuid(), nullable=False),
        sa.Column("delivery_item_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("uninvoiced", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("cost", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("uninvoiced_cost", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "quantity > 0 AND uninvoiced BETWEEN 0 AND quantity", name=op.f("ck_sales_return_items_quantity")
        ),
        sa.CheckConstraint("uninvoiced_cost >= 0 AND cost >= 0", name=op.f("ck_sales_return_items_cost")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "delivery_item_id"],
            ["delivery_items.tenant_id", "delivery_items.id"],
            name=op.f("fk_sales_return_items_tenant_id_delivery_item_id_delivery_items"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "return_id"],
            ["sales_returns.tenant_id", "sales_returns.id"],
            name=op.f("fk_sales_return_items_tenant_id_return_id_sales_returns"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_return_items")),
    )
    op.create_index(
        "ix_sales_return_items_delivery_item",
        "sales_return_items",
        ["tenant_id", "delivery_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_sales_return_items_return", "sales_return_items", ["tenant_id", "return_id"], unique=False
    )
    op.add_column("customers", sa.Column("merged_into_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_customers_tenant_id_merged_into_id_customers"),
        "customers",
        "customers",
        ["tenant_id", "merged_into_id"],
        ["tenant_id", "id"],
    )
    op.add_column("documents", sa.Column("delivery_id", sa.Uuid(), nullable=True))
    op.create_index("ix_documents_delivery", "documents", ["tenant_id", "delivery_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_documents_tenant_id_delivery_id_deliveries"),
        "documents",
        "deliveries",
        ["tenant_id", "delivery_id"],
        ["tenant_id", "id"],
    )
    op.create_check_constraint(
        op.f("ck_customers_merged"), "customers", "merged_into_id IS NULL OR status = 'archived'"
    )
    op.drop_constraint(op.f("ck_documents_one_owner"), "documents", type_="check")
    op.create_check_constraint(
        op.f("ck_documents_one_owner"),
        "documents",
        "num_nonnulls(supplier_id, variant_id, order_id, shipment_id, sample_id, delivery_id) = 1",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_documents_one_owner"), "documents", type_="check")
    op.create_check_constraint(
        op.f("ck_documents_one_owner"),
        "documents",
        "num_nonnulls(supplier_id, variant_id, order_id, shipment_id, sample_id) = 1",
    )
    op.drop_constraint(op.f("ck_customers_merged"), "customers", type_="check")
    op.drop_constraint(op.f("fk_documents_tenant_id_delivery_id_deliveries"), "documents", type_="foreignkey")
    op.drop_index("ix_documents_delivery", table_name="documents")
    op.drop_column("documents", "delivery_id")
    op.drop_constraint(
        op.f("fk_customers_tenant_id_merged_into_id_customers"), "customers", type_="foreignkey"
    )
    op.drop_column("customers", "merged_into_id")
    op.drop_index("ix_sales_return_items_return", table_name="sales_return_items")
    op.drop_index("ix_sales_return_items_delivery_item", table_name="sales_return_items")
    op.drop_table("sales_return_items")
    op.drop_index("ix_sales_allocations_balance", table_name="sales_allocations")
    op.drop_table("sales_allocations")
    op.drop_index("ix_delivery_items_order_item", table_name="delivery_items")
    op.drop_index("ix_delivery_items_delivery", table_name="delivery_items")
    op.drop_index("ix_delivery_items_balance", table_name="delivery_items")
    op.drop_table("delivery_items")
    op.drop_index("ix_credit_note_items_note", table_name="credit_note_items")
    op.drop_index("ix_credit_note_items_invoice_item", table_name="credit_note_items")
    op.drop_table("credit_note_items")
    op.drop_index("ix_sales_returns_page", table_name="sales_returns")
    op.drop_index("ix_sales_returns_delivery", table_name="sales_returns")
    op.drop_table("sales_returns")
    op.drop_index("ix_payment_allocations_payment", table_name="payment_allocations")
    op.drop_index("ix_payment_allocations_invoice", table_name="payment_allocations")
    op.drop_table("payment_allocations")
    op.drop_index("ix_invoice_items_order_item", table_name="invoice_items")
    op.drop_index("ix_invoice_items_invoice", table_name="invoice_items")
    op.drop_table("invoice_items")
    op.drop_index("uq_credit_notes_fiscal", table_name="credit_notes")
    op.drop_index("ix_credit_notes_page", table_name="credit_notes")
    op.drop_index("ix_credit_notes_invoice", table_name="credit_notes")
    op.drop_index("ix_credit_notes_customer", table_name="credit_notes")
    op.drop_table("credit_notes")
    op.drop_index("ix_sales_order_items_order", table_name="sales_order_items")
    op.drop_table("sales_order_items")
    op.drop_index("uq_invoices_fiscal", table_name="invoices")
    op.drop_index("ix_invoices_page", table_name="invoices")
    op.drop_index("ix_invoices_order", table_name="invoices")
    op.drop_index(
        "ix_invoices_open", table_name="invoices", postgresql_where=sa.text("paid + credited < total")
    )
    op.drop_index("ix_invoices_issued", table_name="invoices")
    op.drop_index("ix_invoices_customer", table_name="invoices")
    op.drop_table("invoices")
    op.drop_index("ix_deliveries_page", table_name="deliveries")
    op.drop_index("ix_deliveries_order", table_name="deliveries")
    op.drop_table("deliveries")
    op.drop_index("ix_sales_orders_quotation", table_name="sales_orders")
    op.drop_index("ix_sales_orders_page", table_name="sales_orders")
    op.drop_index(
        "ix_sales_orders_open", table_name="sales_orders", postgresql_where=sa.text("status = 'confirmed'")
    )
    op.drop_index("ix_sales_orders_customer", table_name="sales_orders")
    op.drop_table("sales_orders")
    op.drop_index("ix_quotation_items_quotation", table_name="quotation_items")
    op.drop_table("quotation_items")
    op.drop_table("product_taxes")
    op.drop_index("ix_prices_lookup", table_name="prices")
    op.drop_table("prices")
    op.drop_index("ix_quotations_page", table_name="quotations")
    op.drop_index("ix_quotations_customer", table_name="quotations")
    op.drop_table("quotations")
    op.drop_table("customer_terms")
    op.drop_index(
        "uq_customer_payments_reference",
        table_name="customer_payments",
        postgresql_where=sa.text("reversed_at IS NULL AND reference <> ''"),
    )
    op.drop_index("ix_customer_payments_page", table_name="customer_payments")
    op.drop_index("ix_customer_payments_customer", table_name="customer_payments")
    op.drop_table("customer_payments")
    op.drop_index("ix_sales_tax_rates_code", table_name="sales_tax_rates")
    op.drop_table("sales_tax_rates")
    op.drop_table("sales_settings")
    op.drop_index("uq_price_lists_default", table_name="price_lists", postgresql_where=sa.text("is_default"))
    op.drop_table("price_lists")
