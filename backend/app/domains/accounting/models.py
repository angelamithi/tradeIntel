"""The books: accounts, journal entries and months, and what is only recorded here (expenses, bank statements).

Entries come from the records of the other modules, see `posting.py`. They are only ever added. The database
refuses an entry that does not balance or that lies in a closed month, see migration 0017.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk

TZ = DateTime(timezone=True)
MONEY = Numeric(18, 2)
TYPES = ("asset", "liability", "equity", "income", "cost_of_sales", "expense", "other")
ACCOUNT = (["tenant_id", "account_id"], ["accounts.tenant_id", "accounts.id"])


class AccountingSettings(Base):
    """Exists once the organisation started its books. Its row is the lock for posting and closing."""

    __tablename__ = "accounting_settings"
    __table_args__ = (CheckConstraint("year_starts_in BETWEEN 1 AND 12", name="month"),)

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    year_starts_in: Mapped[int]
    last_entry: Mapped[int] = mapped_column(server_default="0", default=0)
    # Records made before this moment are posted, or named in `waiting`.
    posted_until: Mapped[datetime | None] = mapped_column(TZ)
    waiting: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]", default=list)
    started_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class Account(UuidPk, Timestamps, Base):
    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint("type IN ('" + "', '".join(TYPES) + "')", name="type"),
        CheckConstraint("code ~ '^[0-9]{3,8}$'", name="code"),
        CheckConstraint("NOT is_money OR type = 'asset'", name="money"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "code"),
        UniqueConstraint("tenant_id", "role"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    code: Mapped[str]
    name: Mapped[str]
    type: Mapped[str]
    is_money: Mapped[bool]
    # What the software uses it for. Such an account cannot be closed or change its type.
    role: Mapped[str | None]
    # Kept equal to the records of another module, so nobody posts to it by hand.
    is_control: Mapped[bool]
    is_active: Mapped[bool] = mapped_column(server_default="true", default=True)


class FiscalPeriod(Base):
    """A closed month. An open month has no row or one that was opened again."""

    __tablename__ = "fiscal_periods"
    __table_args__ = (
        CheckConstraint("extract(day from month) = 1", name="first_day"),
        CheckConstraint("status IN ('closed', 'open')", name="status"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    month: Mapped[date] = mapped_column(primary_key=True)
    status: Mapped[str]
    changed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    changed_at: Mapped[datetime] = mapped_column(TZ)
    reason: Mapped[str | None]


class JournalEntry(UuidPk, Base):
    __tablename__ = "journal_entries"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        # Each record is posted once, whoever asks for it and however often.
        UniqueConstraint("tenant_id", "source_kind", "source_id"),
        Index("ix_journal_entries_page", "tenant_id", "created_at", "id"),
        Index("ix_journal_entries_day", "tenant_id", "posted_on"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[int]
    posted_on: Mapped[date]
    source_date: Mapped[date]  # Differs when the month of the record was closed already
    source_kind: Mapped[str]
    source_id: Mapped[UUID]
    source_number: Mapped[str]
    description: Mapped[str]
    created_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))  # Null: by the software
    approved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.clock_timestamp())


class JournalLine(UuidPk, Base):
    __tablename__ = "journal_lines"
    __table_args__ = (
        CheckConstraint("debit >= 0 AND credit >= 0 AND (debit = 0) <> (credit = 0)", name="one_side"),
        CheckConstraint("(currency IS NULL) = (foreign_amount IS NULL)", name="foreign"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "entry_id"], ["journal_entries.tenant_id", "journal_entries.id"]),
        ForeignKeyConstraint(*ACCOUNT),
        ForeignKeyConstraint(["tenant_id", "branch_id"], ["branches.tenant_id", "branches.id"]),
        ForeignKeyConstraint(["tenant_id", "order_id"], ["purchase_orders.tenant_id", "purchase_orders.id"]),
        ForeignKeyConstraint(["tenant_id", "shipment_id"], ["shipments.tenant_id", "shipments.id"]),
        Index("ix_journal_lines_entry", "tenant_id", "entry_id"),
        Index("ix_journal_lines_account", "tenant_id", "account_id", "posted_on"),
        Index("ix_journal_lines_order", "tenant_id", "order_id", postgresql_where=text("order_id IS NOT NULL")),
        Index(
            "ix_journal_lines_shipment", "tenant_id", "shipment_id", postgresql_where=text("shipment_id IS NOT NULL")
        ),
    )  # fmt: skip

    tenant_id: Mapped[UUID]
    entry_id: Mapped[UUID]
    account_id: Mapped[UUID]
    posted_on: Mapped[date]  # Of the entry. Kept here too, so that reports read one table
    debit: Mapped[Decimal] = mapped_column(MONEY)
    credit: Mapped[Decimal] = mapped_column(MONEY)
    branch_id: Mapped[UUID | None]
    order_id: Mapped[UUID | None]
    shipment_id: Mapped[UUID | None]
    # Of money owed in another currency: the same amount there, debit positive
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    foreign_amount: Mapped[Decimal | None] = mapped_column(MONEY)


class ManualJournal(UuidPk, Base):
    """What no other module knows: capital, loans, wear, corrections. Counts once somebody else approved it."""

    __tablename__ = "manual_journals"
    __table_args__ = (
        CheckConstraint("decided_by <> created_by", name="other_person"),
        CheckConstraint("status IN ('submitted', 'approved', 'rejected')", name="status"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(
            ["tenant_id", "reverses_id"], ["journal_entries.tenant_id", "journal_entries.id"]
        ),
        Index("ix_manual_journals_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    entry_on: Mapped[date]
    description: Mapped[str]
    lines: Mapped[list[Any]] = mapped_column(JSONB)
    reverses_id: Mapped[UUID | None]
    status: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    decision_note: Mapped[str | None]


class Expense(UuidPk, Base):
    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("decided_by <> created_by", name="other_person"),
        CheckConstraint("status IN ('submitted', 'approved', 'rejected', 'voided')", name="status"),
        CheckConstraint("net > 0 AND tax >= 0 AND paid BETWEEN 0 AND net + tax", name="amounts"),
        CheckConstraint("paid = 0 OR status = 'approved'", name="paid"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(*ACCOUNT),
        ForeignKeyConstraint(["tenant_id", "branch_id"], ["branches.tenant_id", "branches.id"]),
        Index("ix_expenses_page", "tenant_id", "created_at", "id"),
        # The same bill is not entered twice.
        Index(
            "uq_expenses_bill", "tenant_id", text("lower(payee)"), text("upper(reference)"), unique=True,
            postgresql_where=text("reference <> '' AND status IN ('submitted', 'approved')"),
        ),
    )  # fmt: skip

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    branch_id: Mapped[UUID | None]
    account_id: Mapped[UUID]
    payee: Mapped[str]
    description: Mapped[str]
    reference: Mapped[str]
    expense_on: Mapped[date]
    due_on: Mapped[date]
    net: Mapped[Decimal] = mapped_column(MONEY)  # With any tax that cannot be claimed back
    tax: Mapped[Decimal] = mapped_column(MONEY)  # Only what can be claimed back
    paid: Mapped[Decimal] = mapped_column(MONEY, server_default="0", default=Decimal(0))
    status: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    decision_note: Mapped[str | None]
    voided_at: Mapped[datetime | None] = mapped_column(TZ)


class Disbursement(UuidPk, Base):
    """Money paid for an expense or a cost of a shipment. Records it, moves none."""

    __tablename__ = "disbursements"
    __table_args__ = (
        CheckConstraint("num_nonnulls(expense_id, cost_id) = 1", name="one_target"),
        CheckConstraint(
            "amount > 0 AND exchange_rate > 0 AND base_amount > 0 AND settles >= 0", name="amounts"
        ),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(["tenant_id", "expense_id"], ["expenses.tenant_id", "expenses.id"]),
        ForeignKeyConstraint(["tenant_id", "cost_id"], ["cost_components.tenant_id", "cost_components.id"]),
        ForeignKeyConstraint(["tenant_id", "money_account_id"], ["accounts.tenant_id", "accounts.id"]),
        Index("ix_disbursements_page", "tenant_id", "created_at", "id"),
        Index("ix_disbursements_expense", "tenant_id", "expense_id"),
        Index("ix_disbursements_cost", "tenant_id", "cost_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    expense_id: Mapped[UUID | None]
    cost_id: Mapped[UUID | None]
    amount: Mapped[Decimal] = mapped_column(MONEY)  # In the currency of the cost
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    base_amount: Mapped[Decimal] = mapped_column(MONEY)
    settles: Mapped[Decimal] = mapped_column(MONEY)  # What was owed for it in the books. The rest is exchange
    money_account_id: Mapped[UUID]
    paid_on: Mapped[date]
    reference: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    reversed_at: Mapped[datetime | None] = mapped_column(TZ)
    reversed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    reversal_reason: Mapped[str | None]


class CustomerRefund(UuidPk, Base):
    """Money given back from a payment that is not used for invoices. Somebody else approves it."""

    __tablename__ = "customer_refunds"
    __table_args__ = (
        CheckConstraint("decided_by <> created_by", name="other_person"),
        CheckConstraint("status IN ('submitted', 'approved', 'rejected')", name="status"),
        CheckConstraint("amount > 0", name="amount"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "number"),
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"], ["customer_payments.tenant_id", "customer_payments.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "customer_id"], ["customers.tenant_id", "customers.id"]),
        ForeignKeyConstraint(["tenant_id", "money_account_id"], ["accounts.tenant_id", "accounts.id"]),
        Index("ix_customer_refunds_page", "tenant_id", "created_at", "id"),
        Index("ix_customer_refunds_payment", "tenant_id", "payment_id"),
        Index("ix_customer_refunds_customer", "tenant_id", "customer_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str]
    payment_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    amount: Mapped[Decimal] = mapped_column(MONEY)
    money_account_id: Mapped[UUID]
    paid_on: Mapped[date]
    reference: Mapped[str]
    reason: Mapped[str]
    status: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    decision_note: Mapped[str | None]


class BankLine(UuidPk, Base):
    """One line of a statement of the bank or of M-Pesa, as it was imported."""

    __tablename__ = "bank_lines"
    __table_args__ = (
        CheckConstraint("amount <> 0", name="amount"),
        UniqueConstraint("tenant_id", "id"),
        # Statements overlap. The same line is recognised by its content and its place among equal ones.
        UniqueConstraint("tenant_id", "account_id", "fingerprint"),
        ForeignKeyConstraint(*ACCOUNT),
        Index("ix_bank_lines_page", "tenant_id", "account_id", "booked_on"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    account_id: Mapped[UUID]
    booked_on: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(MONEY)  # Positive: money came in
    reference: Mapped[str]
    description: Mapped[str]
    balance: Mapped[Decimal | None] = mapped_column(MONEY)
    position: Mapped[int]
    fingerprint: Mapped[str]
    imported_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class BankMatch(Base):
    """A line of the books that a line of the statement explains. Each line of the books once."""

    __tablename__ = "bank_matches"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "journal_line_id"], ["journal_lines.tenant_id", "journal_lines.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "bank_line_id"], ["bank_lines.tenant_id", "bank_lines.id"]),
        Index("ix_bank_matches_line", "tenant_id", "bank_line_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    journal_line_id: Mapped[UUID] = mapped_column(primary_key=True)
    bank_line_id: Mapped[UUID]
    matched_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
