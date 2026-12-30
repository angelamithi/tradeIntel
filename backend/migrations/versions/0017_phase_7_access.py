"""Phase 7: row-level security, grants, permissions, and what the database itself refuses in the books"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "accounting_settings",
    "accounts",
    "fiscal_codes",
    "fiscal_connections",
    "fiscal_periods",
    "journal_entries",
    "bank_lines",
    "expenses",
    "manual_journals",
    "payment_connections",
    "journal_lines",
    "bank_matches",
    "customer_refunds",
    "disbursements",
    "payment_notices",
    "fiscal_submissions",
)

# Entries and their lines are only added. Nobody, not even the application, changes or removes one.
GRANTS = """
GRANT SELECT, INSERT, UPDATE (last_entry, posted_until, waiting) ON accounting_settings TO ti_app;
GRANT SELECT, INSERT, UPDATE (name, is_active, updated_at) ON accounts TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, changed_by, changed_at, reason) ON fiscal_periods TO ti_app;
GRANT SELECT, INSERT ON journal_entries, journal_lines, bank_lines TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, decided_by, decided_at, decision_note) ON manual_journals TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, decided_by, decided_at, decision_note) ON customer_refunds TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, paid, decided_by, decided_at, decision_note, voided_at) ON expenses TO ti_app;
GRANT SELECT, INSERT, UPDATE (reversed_at, reversed_by, reversal_reason) ON disbursements TO ti_app;
GRANT SELECT, INSERT, DELETE ON bank_matches TO ti_app;
GRANT SELECT, INSERT, UPDATE (provider, is_active, changed_by, changed_at) ON fiscal_connections TO ti_app;
GRANT SELECT, INSERT, UPDATE (code), DELETE ON fiscal_codes TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, attempts, problem, missing, response, answered_at)
    ON fiscal_submissions TO ti_app;
GRANT SELECT, INSERT, UPDATE (is_active) ON payment_connections TO ti_app;
GRANT SELECT, INSERT, UPDATE (status, problem, payment_id, decided_by, decision_note) ON payment_notices TO ti_app;
GRANT UPDATE (refunded) ON customer_payments TO ti_app;
"""

# Checked when the transaction ends, because an entry is written line by line.
TRIGGERS = """
CREATE FUNCTION app.entry_balances() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    entry uuid := CASE TG_TABLE_NAME WHEN 'journal_entries' THEN (to_jsonb(NEW)->>'id')::uuid
                                     ELSE (to_jsonb(NEW)->>'entry_id')::uuid END;
    lines int; difference numeric; other_days int;
BEGIN
    SELECT count(*), coalesce(sum(l.debit - l.credit), 0), count(*) FILTER (WHERE l.posted_on <> e.posted_on)
      INTO lines, difference, other_days
      FROM public.journal_lines l JOIN public.journal_entries e ON e.tenant_id = l.tenant_id AND e.id = l.entry_id
     WHERE l.tenant_id = NEW.tenant_id AND l.entry_id = entry;
    IF lines < 2 OR difference <> 0 OR other_days <> 0 THEN
        RAISE EXCEPTION 'journal entry % does not balance', entry USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER balances AFTER INSERT OR UPDATE ON journal_entries
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.entry_balances();
CREATE CONSTRAINT TRIGGER balances AFTER INSERT OR UPDATE ON journal_lines
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.entry_balances();

CREATE FUNCTION app.month_is_open() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.fiscal_periods p
                WHERE p.tenant_id = NEW.tenant_id AND p.status = 'closed'
                  AND NEW.posted_on < p.month + interval '1 month') THEN
        RAISE EXCEPTION 'this month is closed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER month_is_open BEFORE INSERT OR UPDATE ON journal_entries
    FOR EACH ROW EXECUTE FUNCTION app.month_is_open();
"""

PERMISSIONS = [
    ("accounting:read", "View accounts, journal, reports, expenses and what is owed", False, False),
    ("accounting:manage", "Start the books and change accounts", True, False),
    ("journal:create", "Propose journal entries", False, False),
    ("journal:approve", "Approve journal entries of others", True, False),
    ("period:close", "Close months and open them again", True, False),
    ("expense:create", "Enter expenses and view their own", False, False),
    ("expense:approve", "Approve expenses and refunds entered by others", True, False),
    ("bank:reconcile", "Import bank statements and compare them with the books", False, False),
    ("report:export", "Export the journal", True, False),
    ("connection:manage", "Connect a tax authority and payment providers", True, False),
]
ROLES = {
    "tenant_owner": [
        "accounting:read",
        "accounting:manage",
        "journal:create",
        "journal:approve",
        "period:close",
        "expense:create",
        "expense:approve",
        "bank:reconcile",
        "report:export",
        "connection:manage",
    ],
    "tenant_administrator": [
        "accounting:read",
        "accounting:manage",
        "journal:create",
        "journal:approve",
        "period:close",
        "expense:create",
        "expense:approve",
        "bank:reconcile",
        "report:export",
        "connection:manage",
    ],
    "procurement_officer": ["expense:create"],
    "warehouse_manager": ["expense:create"],
    "sales_representative": ["expense:create"],
    "accountant": [
        "accounting:read",
        "accounting:manage",
        "journal:create",
        "journal:approve",
        "period:close",
        "expense:create",
        "expense:approve",
        "bank:reconcile",
        "report:export",
    ],
    "auditor": ["accounting:read", "report:export"],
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
    op.execute(TRIGGERS)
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
