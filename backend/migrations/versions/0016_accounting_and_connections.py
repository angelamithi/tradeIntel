"""Phase 7: accounting, bank statements and connections"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

# Supplier credit notes, and money paid back to customers. Autogenerate does not see changed conditions.
CHECKS = (
    ("supplier_payments", "kind", "kind IN ('deposit', 'balance', 'refund', 'credit', 'reversal')"),
    (
        "supplier_payments",
        "amount_sign",
        "amount <> 0 AND (kind <> 'refund' OR amount < 0) "
        "AND (kind NOT IN ('deposit', 'balance', 'credit') OR amount > 0)",
    ),
    (
        "customer_payments",
        "amount",
        "amount > 0 AND allocated >= 0 AND refunded >= 0 AND allocated + refunded <= amount",
    ),
    ("customer_payments", "reversed", "reversed_at IS NULL OR allocated + refunded = 0"),
)


def upgrade() -> None:
    op.create_table(
        "accounting_settings",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("year_starts_in", sa.Integer(), nullable=False),
        sa.Column("last_entry", sa.Integer(), server_default="0", nullable=False),
        sa.Column("posted_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("waiting", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("started_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("year_starts_in BETWEEN 1 AND 12", name=op.f("ck_accounting_settings_month")),
        sa.ForeignKeyConstraint(
            ["started_by"], ["users.id"], name=op.f("fk_accounting_settings_started_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_accounting_settings_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_accounting_settings")),
    )
    op.create_table(
        "accounts",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("is_money", sa.Boolean(), nullable=False),
        sa.Column("role", sa.String(), nullable=True),
        sa.Column("is_control", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("NOT is_money OR type = 'asset'", name=op.f("ck_accounts_money")),
        sa.CheckConstraint("code ~ '^[0-9]{3,8}$'", name=op.f("ck_accounts_code")),
        sa.CheckConstraint(
            "type IN ('asset', 'liability', 'equity', 'income', 'cost_of_sales', 'expense', 'other')",
            name=op.f("ck_accounts_type"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_accounts_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_accounts_tenant_id_code")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_accounts_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "role", name=op.f("uq_accounts_tenant_id_role")),
    )
    op.create_table(
        "fiscal_codes",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ref", sa.String(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.CheckConstraint("kind IN ('tax', 'product')", name=op.f("ck_fiscal_codes_kind")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_fiscal_codes_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", "kind", "ref", name=op.f("pk_fiscal_codes")),
    )
    op.create_table(
        "fiscal_connections",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("changed_by", sa.Uuid(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("provider IN ('sandbox')", name=op.f("ck_fiscal_connections_provider")),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["users.id"], name=op.f("fk_fiscal_connections_changed_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_fiscal_connections_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_fiscal_connections")),
    )
    op.create_table(
        "fiscal_periods",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("changed_by", sa.Uuid(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(), nullable=True),
        sa.CheckConstraint("status IN ('closed', 'open')", name=op.f("ck_fiscal_periods_status")),
        sa.CheckConstraint("extract(day from month) = 1", name=op.f("ck_fiscal_periods_first_day")),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["users.id"], name=op.f("fk_fiscal_periods_changed_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_fiscal_periods_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", "month", name=op.f("pk_fiscal_periods")),
    )
    op.create_table(
        "journal_entries",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("posted_on", sa.Date(), nullable=False),
        sa.Column("source_date", sa.Date(), nullable=False),
        sa.Column("source_kind", sa.String(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("source_number", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["approved_by"], ["users.id"], name=op.f("fk_journal_entries_approved_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_journal_entries_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_journal_entries_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_journal_entries")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_journal_entries_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_journal_entries_tenant_id_number")),
        sa.UniqueConstraint(
            "tenant_id",
            "source_kind",
            "source_id",
            name=op.f("uq_journal_entries_tenant_id_source_kind_source_id"),
        ),
    )
    op.create_index("ix_journal_entries_day", "journal_entries", ["tenant_id", "posted_on"], unique=False)
    op.create_index(
        "ix_journal_entries_page", "journal_entries", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_table(
        "bank_lines",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("booked_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("reference", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("balance", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("imported_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("amount <> 0", name=op.f("ck_bank_lines_amount")),
        sa.ForeignKeyConstraint(["imported_by"], ["users.id"], name=op.f("fk_bank_lines_imported_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "account_id"],
            ["accounts.tenant_id", "accounts.id"],
            name=op.f("fk_bank_lines_tenant_id_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_bank_lines_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bank_lines")),
        sa.UniqueConstraint(
            "tenant_id",
            "account_id",
            "fingerprint",
            name=op.f("uq_bank_lines_tenant_id_account_id_fingerprint"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_bank_lines_tenant_id_id")),
    )
    op.create_index(
        "ix_bank_lines_page", "bank_lines", ["tenant_id", "account_id", "booked_on"], unique=False
    )
    op.create_table(
        "expenses",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("payee", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("reference", sa.String(), nullable=False),
        sa.Column("expense_on", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("net", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("tax", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("paid", sa.Numeric(precision=18, scale=2), server_default="0", nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("paid = 0 OR status = 'approved'", name=op.f("ck_expenses_paid")),
        sa.CheckConstraint(
            "status IN ('submitted', 'approved', 'rejected', 'voided')", name=op.f("ck_expenses_status")
        ),
        sa.CheckConstraint(
            "net > 0 AND tax >= 0 AND paid BETWEEN 0 AND net + tax", name=op.f("ck_expenses_amounts")
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_expenses_created_by_users")),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], name=op.f("fk_expenses_decided_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "account_id"],
            ["accounts.tenant_id", "accounts.id"],
            name=op.f("fk_expenses_tenant_id_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name=op.f("fk_expenses_tenant_id_branch_id_branches"),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_expenses_tenant_id_tenants")),
        sa.CheckConstraint("decided_by <> created_by", name=op.f("ck_expenses_other_person")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_expenses")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_expenses_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_expenses_tenant_id_number")),
    )
    op.create_index("ix_expenses_page", "expenses", ["tenant_id", "created_at", "id"], unique=False)
    op.create_index(
        "uq_expenses_bill",
        "expenses",
        ["tenant_id", sa.literal_column("lower(payee)"), sa.literal_column("upper(reference)")],
        unique=True,
        postgresql_where=sa.text("reference <> '' AND status IN ('submitted', 'approved')"),
    )
    op.create_table(
        "manual_journals",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("entry_on", sa.Date(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reverses_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('submitted', 'approved', 'rejected')", name=op.f("ck_manual_journals_status")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_manual_journals_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_manual_journals_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "reverses_id"],
            ["journal_entries.tenant_id", "journal_entries.id"],
            name=op.f("fk_manual_journals_tenant_id_reverses_id_journal_entries"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_manual_journals_tenant_id_tenants")
        ),
        sa.CheckConstraint("decided_by <> created_by", name=op.f("ck_manual_journals_other_person")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_manual_journals")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_manual_journals_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_manual_journals_tenant_id_number")),
    )
    op.create_index(
        "ix_manual_journals_page", "manual_journals", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_table(
        "payment_connections",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("money_account_id", sa.Uuid(), nullable=True),
        sa.Column("secret", sa.String(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("provider IN ('sandbox')", name=op.f("ck_payment_connections_provider")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_payment_connections_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "money_account_id"],
            ["accounts.tenant_id", "accounts.id"],
            name=op.f("fk_payment_connections_tenant_id_money_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payment_connections_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_connections")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_payment_connections_tenant_id_id")),
    )
    op.create_table(
        "journal_lines",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("posted_on", sa.Date(), nullable=False),
        sa.Column("debit", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("credit", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=True),
        sa.Column("foreign_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(currency IS NULL) = (foreign_amount IS NULL)", name=op.f("ck_journal_lines_foreign")
        ),
        sa.CheckConstraint(
            "debit >= 0 AND credit >= 0 AND (debit = 0) <> (credit = 0)",
            name=op.f("ck_journal_lines_one_side"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "account_id"],
            ["accounts.tenant_id", "accounts.id"],
            name=op.f("fk_journal_lines_tenant_id_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name=op.f("fk_journal_lines_tenant_id_branch_id_branches"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "entry_id"],
            ["journal_entries.tenant_id", "journal_entries.id"],
            name=op.f("fk_journal_lines_tenant_id_entry_id_journal_entries"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["purchase_orders.tenant_id", "purchase_orders.id"],
            name=op.f("fk_journal_lines_tenant_id_order_id_purchase_orders"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "shipment_id"],
            ["shipments.tenant_id", "shipments.id"],
            name=op.f("fk_journal_lines_tenant_id_shipment_id_shipments"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_journal_lines")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_journal_lines_tenant_id_id")),
    )
    op.create_index(
        "ix_journal_lines_account", "journal_lines", ["tenant_id", "account_id", "posted_on"], unique=False
    )
    op.create_index("ix_journal_lines_entry", "journal_lines", ["tenant_id", "entry_id"], unique=False)
    op.create_index(
        "ix_journal_lines_order",
        "journal_lines",
        ["tenant_id", "order_id"],
        unique=False,
        postgresql_where=sa.text("order_id IS NOT NULL"),
    )
    op.create_index(
        "ix_journal_lines_shipment",
        "journal_lines",
        ["tenant_id", "shipment_id"],
        unique=False,
        postgresql_where=sa.text("shipment_id IS NOT NULL"),
    )
    op.create_table(
        "bank_matches",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("journal_line_id", sa.Uuid(), nullable=False),
        sa.Column("bank_line_id", sa.Uuid(), nullable=False),
        sa.Column("matched_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["matched_by"], ["users.id"], name=op.f("fk_bank_matches_matched_by_users")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "bank_line_id"],
            ["bank_lines.tenant_id", "bank_lines.id"],
            name=op.f("fk_bank_matches_tenant_id_bank_line_id_bank_lines"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "journal_line_id"],
            ["journal_lines.tenant_id", "journal_lines.id"],
            name=op.f("fk_bank_matches_tenant_id_journal_line_id_journal_lines"),
        ),
        sa.PrimaryKeyConstraint("tenant_id", "journal_line_id", name=op.f("pk_bank_matches")),
    )
    op.create_index("ix_bank_matches_line", "bank_matches", ["tenant_id", "bank_line_id"], unique=False)
    op.create_table(
        "customer_refunds",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("money_account_id", sa.Uuid(), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("reference", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('submitted', 'approved', 'rejected')", name=op.f("ck_customer_refunds_status")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_customer_refunds_amount")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_customer_refunds_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_customer_refunds_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_customer_refunds_tenant_id_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "money_account_id"],
            ["accounts.tenant_id", "accounts.id"],
            name=op.f("fk_customer_refunds_tenant_id_money_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["customer_payments.tenant_id", "customer_payments.id"],
            name=op.f("fk_customer_refunds_tenant_id_payment_id_customer_payments"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_customer_refunds_tenant_id_tenants")
        ),
        sa.CheckConstraint("decided_by <> created_by", name=op.f("ck_customer_refunds_other_person")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_refunds")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_customer_refunds_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_customer_refunds_tenant_id_number")),
    )
    op.create_index(
        "ix_customer_refunds_customer", "customer_refunds", ["tenant_id", "customer_id"], unique=False
    )
    op.create_index(
        "ix_customer_refunds_page", "customer_refunds", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_index(
        "ix_customer_refunds_payment", "customer_refunds", ["tenant_id", "payment_id"], unique=False
    )
    op.create_table(
        "disbursements",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("expense_id", sa.Uuid(), nullable=True),
        sa.Column("cost_id", sa.Uuid(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("exchange_rate", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("base_amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("settles", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("money_account_id", sa.Uuid(), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("reference", sa.String(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_by", sa.Uuid(), nullable=True),
        sa.Column("reversal_reason", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "amount > 0 AND exchange_rate > 0 AND base_amount > 0 AND settles >= 0",
            name=op.f("ck_disbursements_amounts"),
        ),
        sa.CheckConstraint("num_nonnulls(expense_id, cost_id) = 1", name=op.f("ck_disbursements_one_target")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_disbursements_created_by_users")),
        sa.ForeignKeyConstraint(
            ["reversed_by"], ["users.id"], name=op.f("fk_disbursements_reversed_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "cost_id"],
            ["cost_components.tenant_id", "cost_components.id"],
            name=op.f("fk_disbursements_tenant_id_cost_id_cost_components"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "expense_id"],
            ["expenses.tenant_id", "expenses.id"],
            name=op.f("fk_disbursements_tenant_id_expense_id_expenses"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "money_account_id"],
            ["accounts.tenant_id", "accounts.id"],
            name=op.f("fk_disbursements_tenant_id_money_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_disbursements_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_disbursements")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_disbursements_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_disbursements_tenant_id_number")),
    )
    op.create_index("ix_disbursements_cost", "disbursements", ["tenant_id", "cost_id"], unique=False)
    op.create_index("ix_disbursements_expense", "disbursements", ["tenant_id", "expense_id"], unique=False)
    op.create_index("ix_disbursements_page", "disbursements", ["tenant_id", "created_at", "id"], unique=False)
    op.create_table(
        "payment_notices",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("transaction_id", sa.String(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("account_reference", sa.String(), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("problem", sa.String(), nullable=True),
        sa.Column("payment_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(status = 'recorded') = (payment_id IS NOT NULL)", name=op.f("ck_payment_notices_recorded")
        ),
        sa.CheckConstraint(
            "status IN ('received', 'recorded', 'ignored')", name=op.f("ck_payment_notices_status")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payment_notices_amount")),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_payment_notices_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "connection_id"],
            ["payment_connections.tenant_id", "payment_connections.id"],
            name=op.f("fk_payment_notices_tenant_id_connection_id_payment_connections"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["customer_payments.tenant_id", "customer_payments.id"],
            name=op.f("fk_payment_notices_tenant_id_payment_id_customer_payments"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payment_notices_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_notices")),
        sa.UniqueConstraint(
            "tenant_id",
            "connection_id",
            "transaction_id",
            name=op.f("uq_payment_notices_tenant_id_connection_id_transaction_id"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_payment_notices_tenant_id_id")),
    )
    op.create_index(
        "ix_payment_notices_open",
        "payment_notices",
        ["tenant_id"],
        unique=False,
        postgresql_where=sa.text("status = 'received'"),
    )
    op.create_index(
        "ix_payment_notices_page", "payment_notices", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_table(
        "fiscal_submissions",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=True),
        sa.Column("credit_note_id", sa.Uuid(), nullable=True),
        sa.Column("document_number", sa.String(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("is_sandbox", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("problem", sa.String(), nullable=True),
        sa.Column("missing", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'failed')", name=op.f("ck_fiscal_submissions_status")
        ),
        sa.CheckConstraint(
            "num_nonnulls(invoice_id, credit_note_id) = 1", name=op.f("ck_fiscal_submissions_one_document")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "credit_note_id"],
            ["credit_notes.tenant_id", "credit_notes.id"],
            name=op.f("fk_fiscal_submissions_tenant_id_credit_note_id_credit_notes"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name=op.f("fk_fiscal_submissions_tenant_id_invoice_id_invoices"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_fiscal_submissions_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fiscal_submissions")),
        sa.UniqueConstraint(
            "tenant_id", "credit_note_id", name=op.f("uq_fiscal_submissions_tenant_id_credit_note_id")
        ),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_fiscal_submissions_tenant_id_id")),
        sa.UniqueConstraint(
            "tenant_id", "invoice_id", name=op.f("uq_fiscal_submissions_tenant_id_invoice_id")
        ),
    )
    op.create_index(
        "ix_fiscal_submissions_page", "fiscal_submissions", ["tenant_id", "created_at", "id"], unique=False
    )
    op.add_column(
        "customer_payments",
        sa.Column("refunded", sa.Numeric(precision=18, scale=2), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("customer_payments", sa.Column("money_account_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_customer_payments_tenant_id_money_account_id_accounts"),
        "customer_payments",
        "accounts",
        ["tenant_id", "money_account_id"],
        ["tenant_id", "id"],
    )
    op.add_column("supplier_payments", sa.Column("money_account_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_supplier_payments_tenant_id_money_account_id_accounts"),
        "supplier_payments",
        "accounts",
        ["tenant_id", "money_account_id"],
        ["tenant_id", "id"],
    )
    for table, name, condition in CHECKS:
        op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
        op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition)


def downgrade() -> None:
    raise NotImplementedError("The books are not removed by a downgrade. Recreate the development database.")
