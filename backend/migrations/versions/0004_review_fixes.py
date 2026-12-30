"""Phase 1 review: page indexes, idempotency purge, renewal of the first owner's invitation"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_memberships_page", "memberships", ["tenant_id", "created_at", "id"])
    op.create_index("ix_invitations_page", "invitations", ["tenant_id", "created_at", "id"])
    op.create_index("ix_branches_page", "branches", ["tenant_id", "created_at", "id"])
    op.create_index("ix_tenants_page", "tenants", ["created_at", "id"])

    # The relay role may delete expired keys of every tenant. It can read only their age, not their content.
    op.execute("GRANT SELECT (created_at), DELETE ON idempotency_records TO ti_worker")
    op.execute(
        "CREATE POLICY expired ON idempotency_records TO ti_worker USING (created_at < now() - interval '7 days')"
    )

    # The platform may ask for one thing in an existing tenant. The worker checks that nobody has joined yet.
    op.execute("GRANT UPDATE (contact_email) ON tenants TO ti_platform")
    op.execute(
        "ALTER POLICY platform_publish ON outbox_events "
        "WITH CHECK (app.tenant_is_new(tenant_id) OR event_type = 'owner_invitation.renew')"
    )


def downgrade() -> None:
    op.execute("ALTER POLICY platform_publish ON outbox_events WITH CHECK (app.tenant_is_new(tenant_id))")
    op.execute("REVOKE UPDATE (contact_email) ON tenants FROM ti_platform")
    op.execute("DROP POLICY expired ON idempotency_records")
    op.execute("REVOKE ALL ON idempotency_records FROM ti_worker")
    for name, table in (
        ("ix_tenants_page", "tenants"),
        ("ix_branches_page", "branches"),
        ("ix_invitations_page", "invitations"),
        ("ix_memberships_page", "memberships"),
    ):
        op.drop_index(name, table)
