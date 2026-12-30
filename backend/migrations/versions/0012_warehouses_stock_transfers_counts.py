"""warehouses stock transfers counts"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "warehouses",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name=op.f("fk_warehouses_tenant_id_branch_id_branches"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_warehouses_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_warehouses")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_warehouses_tenant_id_code")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_warehouses_tenant_id_id")),
    )
    op.create_index("ix_warehouses_branch", "warehouses", ["tenant_id", "branch_id"], unique=False)
    op.create_table(
        "bins",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("is_hold", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=op.f("fk_bins_tenant_id_warehouse_id_warehouses"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_bins_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bins")),
        sa.UniqueConstraint(
            "tenant_id", "warehouse_id", "code", name=op.f("uq_bins_tenant_id_warehouse_id_code")
        ),
        sa.UniqueConstraint(
            "tenant_id", "warehouse_id", "id", name=op.f("uq_bins_tenant_id_warehouse_id_id")
        ),
    )
    op.create_table(
        "stock_adjustments",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("submitted_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('opening', 'found', 'damage', 'loss', 'supplier_return', 'internal_use')",
            name=op.f("ck_stock_adjustments_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('submitted', 'approved', 'rejected', 'cancelled')",
            name=op.f("ck_stock_adjustments_status"),
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_stock_adjustments_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by"], ["users.id"], name=op.f("fk_stock_adjustments_submitted_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=op.f("fk_stock_adjustments_tenant_id_warehouse_id_warehouses"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_stock_adjustments_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_adjustments")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_stock_adjustments_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_stock_adjustments_tenant_id_number")),
    )
    op.create_index(
        "ix_stock_adjustments_page", "stock_adjustments", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_table(
        "stocktakes",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("note", sa.String(), server_default="", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("submitted_by", sa.Uuid(), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('counting', 'submitted', 'approved', 'cancelled')", name=op.f("ck_stocktakes_status")
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_stocktakes_created_by_users")),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], name=op.f("fk_stocktakes_decided_by_users")),
        sa.ForeignKeyConstraint(
            ["submitted_by"], ["users.id"], name=op.f("fk_stocktakes_submitted_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=op.f("fk_stocktakes_tenant_id_warehouse_id_warehouses"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_stocktakes_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stocktakes")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_stocktakes_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_stocktakes_tenant_id_number")),
    )
    op.create_index("ix_stocktakes_page", "stocktakes", ["tenant_id", "created_at", "id"], unique=False)
    op.create_index(
        "uq_stocktakes_open",
        "stocktakes",
        ["tenant_id", "warehouse_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('counting', 'submitted')"),
    )
    op.create_table(
        "transfers",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("from_warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("to_warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("note", sa.String(), server_default="", nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("sent_by", sa.Uuid(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_by", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("loss_reason", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('requested', 'in_transit', 'received', 'cancelled')", name=op.f("ck_transfers_status")
        ),
        sa.CheckConstraint("from_warehouse_id <> to_warehouse_id", name=op.f("ck_transfers_two_places")),
        sa.ForeignKeyConstraint(["received_by"], ["users.id"], name=op.f("fk_transfers_received_by_users")),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], name=op.f("fk_transfers_requested_by_users")),
        sa.ForeignKeyConstraint(["sent_by"], ["users.id"], name=op.f("fk_transfers_sent_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "from_warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=op.f("fk_transfers_tenant_id_from_warehouse_id_warehouses"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "to_warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=op.f("fk_transfers_tenant_id_to_warehouse_id_warehouses"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_transfers_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transfers")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_transfers_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_transfers_tenant_id_number")),
    )
    op.create_index("ix_transfers_page", "transfers", ["tenant_id", "created_at", "id"], unique=False)
    op.create_table(
        "reorder_rules",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("minimum", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("target", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.CheckConstraint("minimum > 0 AND target >= minimum", name=op.f("ck_reorder_rules_levels")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_reorder_rules_tenant_id_variant_id_variants"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=op.f("fk_reorder_rules_tenant_id_warehouse_id_warehouses"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_reorder_rules_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", "warehouse_id", "variant_id", name=op.f("pk_reorder_rules")),
    )
    op.create_index("ix_reorder_rules_variant", "reorder_rules", ["tenant_id", "variant_id"], unique=False)
    op.create_table(
        "reservations",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("note", sa.String(), nullable=False),
        sa.Column("expires_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("close_reason", sa.String(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'released', 'expired')", name=op.f("ck_reservations_status")
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_reservations_quantity")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_reservations_created_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_reservations_tenant_id_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_reservations_tenant_id_variant_id_variants"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=op.f("fk_reservations_tenant_id_warehouse_id_warehouses"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_reservations_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reservations")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_reservations_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_reservations_tenant_id_number")),
    )
    op.create_index(
        "ix_reservations_expiry",
        "reservations",
        ["tenant_id", "expires_on"],
        unique=False,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index("ix_reservations_page", "reservations", ["tenant_id", "created_at", "id"], unique=False)
    op.create_table(
        "stock_items",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), server_default=sa.text("0"), nullable=False),
        sa.Column("value", sa.Numeric(precision=18, scale=2), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("quantity > 0 OR value = 0", name=op.f("ck_stock_items_no_value_without_goods")),
        sa.CheckConstraint("quantity >= 0 AND value >= 0", name=op.f("ck_stock_items_not_negative")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_stock_items_tenant_id_variant_id_variants"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_stock_items_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("tenant_id", "variant_id", name=op.f("pk_stock_items")),
    )
    op.create_table(
        "transfer_lines",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("transfer_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_transfer_lines_quantity")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "transfer_id"],
            ["transfers.tenant_id", "transfers.id"],
            name=op.f("fk_transfer_lines_tenant_id_transfer_id_transfers"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_transfer_lines_tenant_id_variant_id_variants"),
        ),
        sa.PrimaryKeyConstraint("tenant_id", "transfer_id", "variant_id", name=op.f("pk_transfer_lines")),
    )
    op.create_table(
        "stock_batches",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("receipt_item_id", sa.Uuid(), nullable=True),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("lot", sa.String(), nullable=True),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column("quantity_in", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("value_in", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("cost_status", sa.String(), nullable=False),
        sa.Column(
            "layer_quantity", sa.Numeric(precision=18, scale=6), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "layer_value", sa.Numeric(precision=18, scale=2), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "cost_status IN ('missing', 'provisional', 'final')", name=op.f("ck_stock_batches_cost_status")
        ),
        sa.CheckConstraint("source IN ('receipt', 'opening')", name=op.f("ck_stock_batches_source")),
        sa.CheckConstraint("layer_quantity >= 0 AND layer_value >= 0", name=op.f("ck_stock_batches_layer")),
        sa.CheckConstraint("quantity_in > 0 AND value_in >= 0", name=op.f("ck_stock_batches_received")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "receipt_item_id"],
            ["goods_receipt_items.tenant_id", "goods_receipt_items.id"],
            name=op.f("fk_stock_batches_tenant_id_receipt_item_id_goods_receipt_items"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_stock_batches_tenant_id_variant_id_variants"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_stock_batches_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_batches")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_stock_batches_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_stock_batches_tenant_id_number")),
    )
    op.create_index(
        "ix_stock_batches_variant", "stock_batches", ["tenant_id", "variant_id", "received_on"], unique=False
    )
    op.create_index(
        "uq_stock_batches_receipt_item", "stock_batches", ["tenant_id", "receipt_item_id"], unique=True
    )
    op.create_table(
        "stock_adjustment_items",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("adjustment_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=True),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("bin_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("unit_cost", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("lot", sa.String(), nullable=True),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(batch_id IS NULL) = (unit_cost IS NOT NULL)",
            name=op.f("ck_stock_adjustment_items_new_goods_have_a_cost"),
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_stock_adjustment_items_quantity")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "adjustment_id"],
            ["stock_adjustments.tenant_id", "stock_adjustments.id"],
            name=op.f("fk_stock_adjustment_items_tenant_id_adjustment_id_stock_adjustments"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["stock_batches.tenant_id", "stock_batches.id"],
            name=op.f("fk_stock_adjustment_items_tenant_id_batch_id_stock_batches"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["variants.tenant_id", "variants.id"],
            name=op.f("fk_stock_adjustment_items_tenant_id_variant_id_variants"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id", "bin_id"],
            ["bins.tenant_id", "bins.warehouse_id", "bins.id"],
            name=op.f("fk_stock_adjustment_items_tenant_id_warehouse_id_bin_id_bins"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_adjustment_items")),
    )
    op.create_index(
        "ix_stock_adjustment_items_adjustment",
        "stock_adjustment_items",
        ["tenant_id", "adjustment_id"],
        unique=False,
    )
    op.create_table(
        "stock_balances",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("bin_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("on_hand", sa.Numeric(precision=18, scale=6), server_default=sa.text("0"), nullable=False),
        sa.Column("reserved", sa.Numeric(precision=18, scale=6), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("reserved >= 0 AND on_hand >= reserved", name=op.f("ck_stock_balances_available")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["stock_batches.tenant_id", "stock_batches.id"],
            name=op.f("fk_stock_balances_tenant_id_batch_id_stock_batches"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id", "bin_id"],
            ["bins.tenant_id", "bins.warehouse_id", "bins.id"],
            name=op.f("fk_stock_balances_tenant_id_warehouse_id_bin_id_bins"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_stock_balances_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", "batch_id", "bin_id", name=op.f("pk_stock_balances")),
    )
    op.create_index(
        "ix_stock_balances_bin", "stock_balances", ["tenant_id", "warehouse_id", "bin_id"], unique=False
    )
    op.create_index(
        "ix_stock_balances_variant",
        "stock_balances",
        ["tenant_id", "variant_id", "warehouse_id"],
        unique=False,
    )
    op.create_table(
        "stock_movements",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=True),
        sa.Column("bin_id", sa.Uuid(), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("value", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("expense", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("reference_kind", sa.String(), nullable=False),
        sa.Column("reference_id", sa.Uuid(), nullable=False),
        sa.Column("reference_number", sa.String(), nullable=False),
        sa.Column("note", sa.String(), server_default="", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(warehouse_id IS NULL) = (bin_id IS NULL)", name=op.f("ck_stock_movements_place")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_stock_movements_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["stock_batches.tenant_id", "stock_batches.id"],
            name=op.f("fk_stock_movements_tenant_id_batch_id_stock_batches"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "variant_id"],
            ["stock_items.tenant_id", "stock_items.variant_id"],
            name=op.f("fk_stock_movements_tenant_id_variant_id_stock_items"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id", "bin_id"],
            ["bins.tenant_id", "bins.warehouse_id", "bins.id"],
            name=op.f("fk_stock_movements_tenant_id_warehouse_id_bin_id_bins"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_stock_movements_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_movements")),
    )
    op.create_index("ix_stock_movements_batch", "stock_movements", ["tenant_id", "batch_id"], unique=False)
    op.create_index(
        "ix_stock_movements_page", "stock_movements", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_index(
        "ix_stock_movements_reference", "stock_movements", ["tenant_id", "reference_id"], unique=False
    )
    op.create_index(
        "ix_stock_movements_variant",
        "stock_movements",
        ["tenant_id", "variant_id", "created_at", "id"],
        unique=False,
    )
    op.create_table(
        "stocktake_lines",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("stocktake_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("bin_id", sa.Uuid(), nullable=False),
        sa.Column("expected", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("counted", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("counted_by", sa.Uuid(), nullable=True),
        sa.Column("counted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("(counted IS NULL) = (expected IS NULL)", name=op.f("ck_stocktake_lines_counted")),
        sa.CheckConstraint("counted >= 0", name=op.f("ck_stocktake_lines_not_negative")),
        sa.ForeignKeyConstraint(
            ["counted_by"], ["users.id"], name=op.f("fk_stocktake_lines_counted_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["stock_batches.tenant_id", "stock_batches.id"],
            name=op.f("fk_stocktake_lines_tenant_id_batch_id_stock_batches"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "stocktake_id"],
            ["stocktakes.tenant_id", "stocktakes.id"],
            name=op.f("fk_stocktake_lines_tenant_id_stocktake_id_stocktakes"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id", "bin_id"],
            ["bins.tenant_id", "bins.warehouse_id", "bins.id"],
            name=op.f("fk_stocktake_lines_tenant_id_warehouse_id_bin_id_bins"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stocktake_lines")),
        sa.UniqueConstraint(
            "tenant_id",
            "stocktake_id",
            "batch_id",
            "bin_id",
            name=op.f("uq_stocktake_lines_tenant_id_stocktake_id_batch_id_bin_id"),
        ),
    )
    op.create_table(
        "transfer_items",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("transfer_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("sent", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("received", sa.Numeric(precision=18, scale=6), server_default=sa.text("0"), nullable=False),
        sa.Column("lost", sa.Numeric(precision=18, scale=6), server_default=sa.text("0"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "sent > 0 AND received >= 0 AND lost >= 0 AND received + lost <= sent",
            name=op.f("ck_transfer_items_moved"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["stock_batches.tenant_id", "stock_batches.id"],
            name=op.f("fk_transfer_items_tenant_id_batch_id_stock_batches"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "transfer_id"],
            ["transfers.tenant_id", "transfers.id"],
            name=op.f("fk_transfer_items_tenant_id_transfer_id_transfers"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transfer_items")),
    )
    op.create_index("ix_transfer_items_batch", "transfer_items", ["tenant_id", "batch_id"], unique=False)
    op.create_index(
        "ix_transfer_items_transfer", "transfer_items", ["tenant_id", "transfer_id"], unique=False
    )
    op.create_index("ix_transfer_items_variant", "transfer_items", ["tenant_id", "variant_id"], unique=False)
    op.create_table(
        "reservation_lines",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("reservation_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("bin_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_reservation_lines_quantity")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id", "bin_id"],
            ["stock_balances.tenant_id", "stock_balances.batch_id", "stock_balances.bin_id"],
            name=op.f("fk_reservation_lines_tenant_id_batch_id_bin_id_stock_balances"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "reservation_id"],
            ["reservations.tenant_id", "reservations.id"],
            name=op.f("fk_reservation_lines_tenant_id_reservation_id_reservations"),
        ),
        sa.PrimaryKeyConstraint(
            "tenant_id", "reservation_id", "batch_id", "bin_id", name=op.f("pk_reservation_lines")
        ),
    )
    op.add_column("goods_receipts", sa.Column("warehouse_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_goods_receipts_tenant_id_warehouse_id_warehouses"),
        "goods_receipts",
        "warehouses",
        ["tenant_id", "warehouse_id"],
        ["tenant_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_goods_receipts_tenant_id_warehouse_id_warehouses"), "goods_receipts", type_="foreignkey"
    )
    op.drop_column("goods_receipts", "warehouse_id")
    op.drop_table("reservation_lines")
    op.drop_index("ix_transfer_items_variant", table_name="transfer_items")
    op.drop_index("ix_transfer_items_transfer", table_name="transfer_items")
    op.drop_index("ix_transfer_items_batch", table_name="transfer_items")
    op.drop_table("transfer_items")
    op.drop_table("stocktake_lines")
    op.drop_index("ix_stock_movements_variant", table_name="stock_movements")
    op.drop_index("ix_stock_movements_reference", table_name="stock_movements")
    op.drop_index("ix_stock_movements_page", table_name="stock_movements")
    op.drop_index("ix_stock_movements_batch", table_name="stock_movements")
    op.drop_table("stock_movements")
    op.drop_index("ix_stock_balances_variant", table_name="stock_balances")
    op.drop_index("ix_stock_balances_bin", table_name="stock_balances")
    op.drop_table("stock_balances")
    op.drop_index("ix_stock_adjustment_items_adjustment", table_name="stock_adjustment_items")
    op.drop_table("stock_adjustment_items")
    op.drop_index("uq_stock_batches_receipt_item", table_name="stock_batches")
    op.drop_index("ix_stock_batches_variant", table_name="stock_batches")
    op.drop_table("stock_batches")
    op.drop_table("transfer_lines")
    op.drop_table("stock_items")
    op.drop_index("ix_reservations_page", table_name="reservations")
    op.drop_index(
        "ix_reservations_expiry", table_name="reservations", postgresql_where=sa.text("status = 'active'")
    )
    op.drop_table("reservations")
    op.drop_index("ix_reorder_rules_variant", table_name="reorder_rules")
    op.drop_table("reorder_rules")
    op.drop_index("ix_transfers_page", table_name="transfers")
    op.drop_table("transfers")
    op.drop_index(
        "uq_stocktakes_open",
        table_name="stocktakes",
        postgresql_where=sa.text("status IN ('counting', 'submitted')"),
    )
    op.drop_index("ix_stocktakes_page", table_name="stocktakes")
    op.drop_table("stocktakes")
    op.drop_index("ix_stock_adjustments_page", table_name="stock_adjustments")
    op.drop_table("stock_adjustments")
    op.drop_table("bins")
    op.drop_index("ix_warehouses_branch", table_name="warehouses")
    op.drop_table("warehouses")
