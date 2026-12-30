"""Phase 8: plans, charges, support access, privacy, leaving, system checks"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plans",
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("seat_limit", sa.Integer(), nullable=False),
        sa.Column("storage_mb", sa.Integer(), nullable=False),
        sa.Column("ai_monthly_tokens", sa.Integer(), nullable=False),
        sa.Column(
            "modules_off", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("monthly_price", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("code ~ '^[a-z][a-z0-9_-]{1,30}$'", name=op.f("ck_plans_code")),
        sa.CheckConstraint("(monthly_price IS NULL) = (currency IS NULL)", name=op.f("ck_plans_price")),
        sa.CheckConstraint("monthly_price >= 0", name=op.f("ck_plans_price_not_negative")),
        sa.CheckConstraint(
            "seat_limit > 0 AND storage_mb >= 0 AND ai_monthly_tokens >= 0", name=op.f("ck_plans_limits")
        ),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_plans")),
    )
    op.create_table(
        "system_checks",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("ok_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_system_checks")),
    )
    op.create_table(
        "announcements",
        sa.Column("severity", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "severity IN ('info', 'warning', 'incident')", name=op.f("ck_announcements_severity")
        ),
        sa.CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name=op.f("ck_announcements_period")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_announcements_created_by_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_announcements")),
    )
    op.create_index("ix_announcements_page", "announcements", ["created_at", "id"], unique=False)
    op.create_table(
        "charges",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_to", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(), server_default="open", nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=True),
        sa.Column("reference", sa.String(), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("(status = 'paid') = (paid_on IS NOT NULL)", name=op.f("ck_charges_paid")),
        sa.CheckConstraint("status IN ('open', 'paid', 'cancelled')", name=op.f("ck_charges_status")),
        sa.CheckConstraint("amount > 0", name=op.f("ck_charges_amount")),
        sa.CheckConstraint("period_to >= period_from", name=op.f("ck_charges_period")),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_charges_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_charges")),
        sa.UniqueConstraint("number", name=op.f("uq_charges_number")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_charges_tenant_id_id")),
    )
    op.create_index("ix_charges_page", "charges", ["tenant_id", "created_at", "id"], unique=False)
    op.create_index(
        "uq_charges_period",
        "charges",
        ["tenant_id", "period_from"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled'"),
    )
    op.create_table(
        "closures",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column(
            "requested_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("closes_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("erase_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("hold_reason", sa.String(), nullable=True),
        sa.Column("erased_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('requested', 'withdrawn', 'closed', 'erased')", name=op.f("ck_closures_status")
        ),
        sa.CheckConstraint("erase_after >= closes_at", name=op.f("ck_closures_order")),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], name=op.f("fk_closures_requested_by_users")),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=op.f("fk_closures_tenant_id_tenants")),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_closures")),
    )
    op.create_table(
        "privacy_notices",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("language", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("published_by", sa.Uuid(), nullable=False),
        sa.Column(
            "published_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("language IN ('en', 'sw')", name=op.f("ck_privacy_notices_language")),
        sa.ForeignKeyConstraint(
            ["published_by"], ["users.id"], name=op.f("fk_privacy_notices_published_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_privacy_notices_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_privacy_notices")),
        sa.UniqueConstraint(
            "tenant_id", "language", "version", name=op.f("uq_privacy_notices_tenant_id_language_version")
        ),
    )
    op.create_table(
        "processing_activities",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("purpose", sa.String(), nullable=False),
        sa.Column("basis", sa.String(), nullable=False),
        sa.Column("people", sa.String(), nullable=False),
        sa.Column("data", sa.String(), nullable=False),
        sa.Column("recipients", sa.String(), server_default="", nullable=False),
        sa.Column("kept_for", sa.String(), nullable=False),
        sa.Column("abroad", sa.String(), server_default="", nullable=False),
        sa.Column("reviewed_on", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "basis IN ('consent', 'contract', 'legal_obligation', 'vital_interests', 'public_interest', 'legitimate_interests')",
            name=op.f("ck_processing_activities_basis"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_processing_activities_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processing_activities")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_processing_activities_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_processing_activities_tenant_id_name")),
    )
    op.create_index(
        "ix_processing_activities_page",
        "processing_activities",
        ["tenant_id", "created_at", "id"],
        unique=False,
    )
    op.create_table(
        "support_access",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("user_name", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("areas", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("hours", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), server_default="requested", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "decided_by IS NULL OR decided_by <> user_id OR status <> 'approved'",
            name=op.f("ck_support_access_other_person"),
        ),
        sa.CheckConstraint(
            "status <> 'approved' OR (decided_by IS NOT NULL AND expires_at IS NOT NULL)",
            name=op.f("ck_support_access_approved"),
        ),
        sa.CheckConstraint(
            "status IN ('requested', 'approved', 'refused', 'ended')", name=op.f("ck_support_access_status")
        ),
        sa.CheckConstraint("hours BETWEEN 1 AND 72", name=op.f("ck_support_access_hours")),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_support_access_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_support_access_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_support_access_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_access")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_support_access_tenant_id_id")),
    )
    op.create_index(
        "ix_support_access_page", "support_access", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_index(
        "ix_support_access_user",
        "support_access",
        ["user_id"],
        unique=False,
        postgresql_where=sa.text("status = 'approved'"),
    )
    op.create_index(
        "uq_support_access_open",
        "support_access",
        ["tenant_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('requested', 'approved')"),
    )
    op.create_table(
        "tenant_exports",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("with_files", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(), server_default="queued", nullable=False),
        sa.Column("problem", sa.String(), nullable=True),
        sa.Column("tables", sa.Integer(), nullable=True),
        sa.Column("rows", sa.Integer(), nullable=True),
        sa.Column("byte_size", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'ready', 'failed', 'removed')",
            name=op.f("ck_tenant_exports_status"),
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["users.id"], name=op.f("fk_tenant_exports_requested_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_tenant_exports_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenant_exports")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_tenant_exports_tenant_id_id")),
    )
    op.create_index(
        "ix_tenant_exports_page", "tenant_exports", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_index(
        "uq_tenant_exports_open",
        "tenant_exports",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_table(
        "export_chunks",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("export_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "export_id"],
            ["tenant_exports.tenant_id", "tenant_exports.id"],
            name=op.f("fk_export_chunks_tenant_id_export_id_tenant_exports"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "export_id", "position", name=op.f("pk_export_chunks")),
    )
    op.create_table(
        "privacy_requests",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("person", sa.String(), nullable=True),
        sa.Column("contact", sa.String(), nullable=True),
        sa.Column("details", sa.String(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(), server_default="open", nullable=False),
        sa.Column("identity_note", sa.String(), server_default="", nullable=False),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("closed_by", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(status = 'open') = (closed_at IS NULL)", name=op.f("ck_privacy_requests_closed")
        ),
        sa.CheckConstraint(
            "kind IN ('access', 'copy', 'correction', 'erasure', 'objection')",
            name=op.f("ck_privacy_requests_kind"),
        ),
        sa.CheckConstraint(
            "status <> 'done' OR identity_note <> ''", name=op.f("ck_privacy_requests_identity")
        ),
        sa.CheckConstraint("status IN ('open', 'done', 'refused')", name=op.f("ck_privacy_requests_status")),
        sa.ForeignKeyConstraint(
            ["closed_by"], ["users.id"], name=op.f("fk_privacy_requests_closed_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_privacy_requests_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_privacy_requests_tenant_id_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_privacy_requests_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_privacy_requests")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_privacy_requests_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_privacy_requests_tenant_id_number")),
    )
    op.create_index(
        "ix_privacy_requests_page", "privacy_requests", ["tenant_id", "created_at", "id"], unique=False
    )
    op.add_column("documents", sa.Column("expense_id", sa.Uuid(), nullable=True))
    op.create_index("ix_documents_expense", "documents", ["tenant_id", "expense_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_documents_tenant_id_expense_id_expenses"),
        "documents",
        "expenses",
        ["tenant_id", "expense_id"],
        ["tenant_id", "id"],
    )
    op.add_column(
        "subscriptions", sa.Column("ai_monthly_tokens", sa.Integer(), server_default="500000", nullable=False)
    )
    op.add_column(
        "subscriptions",
        sa.Column(
            "modules_off", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
    )
    op.drop_constraint(op.f("ck_documents_one_owner"), "documents")
    op.create_check_constraint(
        op.f("ck_documents_one_owner"),
        "documents",
        "num_nonnulls(supplier_id, variant_id, order_id, shipment_id, sample_id, delivery_id, expense_id) = 1",
    )
    # A first plan, and one for each name that was typed before plans existed. None has a price yet.
    op.execute(
        "INSERT INTO plans (code, name, seat_limit, storage_mb, ai_monthly_tokens) "
        "VALUES ('starter', 'Starter', 10, 2048, 1000000)"
    )
    op.execute("ALTER TABLE subscriptions NO FORCE ROW LEVEL SECURITY")
    op.execute(
        "INSERT INTO plans (code, name, seat_limit, storage_mb, ai_monthly_tokens) "
        "SELECT plan_code, initcap(plan_code), max(seat_limit), max(photo_quota_mb), 5000000 FROM subscriptions "
        "WHERE plan_code ~ '^[a-z][a-z0-9_-]{1,30}$' GROUP BY plan_code ON CONFLICT DO NOTHING"
    )
    op.execute(
        "UPDATE subscriptions SET plan_code = 'starter' WHERE plan_code NOT IN (SELECT code FROM plans)"
    )
    # Nobody loses anything on the day of the change.
    op.execute("UPDATE subscriptions SET ai_monthly_tokens = 5000000")
    op.execute("ALTER TABLE subscriptions FORCE ROW LEVEL SECURITY")
    op.create_foreign_key(
        op.f("fk_subscriptions_plan_code_plans"), "subscriptions", "plans", ["plan_code"], ["code"]
    )


def downgrade() -> None:
    raise NotImplementedError("Restore a backup instead.")
