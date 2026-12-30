"""Connections to the tax authority and to payment providers. Today only sandboxes exist, see ADR-0029."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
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

from app.core.db import Base, UuidPk

TZ = DateTime(timezone=True)


class FiscalConnection(Base):
    __tablename__ = "fiscal_connections"
    __table_args__ = (CheckConstraint("provider IN ('sandbox')", name="provider"),)

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    provider: Mapped[str]
    is_active: Mapped[bool]
    changed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    changed_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class FiscalCode(Base):
    """What the authority calls our tax codes and products. Entered by the organisation, never supplied."""

    __tablename__ = "fiscal_codes"
    __table_args__ = (CheckConstraint("kind IN ('tax', 'product')", name="kind"),)

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(primary_key=True)  # Tax code, or ID of the product
    code: Mapped[str]


class FiscalSubmission(UuidPk, Base):
    """One document on its way to the authority. A sandbox answer is never shown as a tax reference."""

    __tablename__ = "fiscal_submissions"
    __table_args__ = (
        CheckConstraint("num_nonnulls(invoice_id, credit_note_id) = 1", name="one_document"),
        CheckConstraint("status IN ('pending', 'accepted', 'failed')", name="status"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "invoice_id"),
        UniqueConstraint("tenant_id", "credit_note_id"),
        ForeignKeyConstraint(["tenant_id", "invoice_id"], ["invoices.tenant_id", "invoices.id"]),
        ForeignKeyConstraint(["tenant_id", "credit_note_id"], ["credit_notes.tenant_id", "credit_notes.id"]),
        Index("ix_fiscal_submissions_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    invoice_id: Mapped[UUID | None]
    credit_note_id: Mapped[UUID | None]
    document_number: Mapped[str]
    provider: Mapped[str]
    is_sandbox: Mapped[bool]
    status: Mapped[str]
    attempts: Mapped[int] = mapped_column(server_default="0", default=0)
    problem: Mapped[str | None]  # A code. What the provider wrote is never stored as it is
    missing: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]", default=list)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    answered_at: Mapped[datetime | None] = mapped_column(TZ)


class PaymentConnection(UuidPk, Base):
    """A provider that reports payments of customers. The secret signs what it sends."""

    __tablename__ = "payment_connections"
    __table_args__ = (
        CheckConstraint("provider IN ('sandbox')", name="provider"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "money_account_id"], ["accounts.tenant_id", "accounts.id"]),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    provider: Mapped[str]
    name: Mapped[str]
    method: Mapped[str]
    money_account_id: Mapped[UUID | None]
    secret: Mapped[str]  # Encrypted
    is_active: Mapped[bool]
    # Payments are recorded in this person's name and only while they may record payments.
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class PaymentNotice(UuidPk, Base):
    """What a provider reported. Becomes a payment by itself only if it names an open invoice."""

    __tablename__ = "payment_notices"
    __table_args__ = (
        CheckConstraint("status IN ('received', 'recorded', 'ignored')", name="status"),
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint("(status = 'recorded') = (payment_id IS NOT NULL)", name="recorded"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "connection_id", "transaction_id"),  # Repeats change nothing
        ForeignKeyConstraint(
            ["tenant_id", "connection_id"], ["payment_connections.tenant_id", "payment_connections.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"], ["customer_payments.tenant_id", "customer_payments.id"]
        ),
        Index("ix_payment_notices_page", "tenant_id", "created_at", "id"),
        Index("ix_payment_notices_open", "tenant_id", postgresql_where=text("status = 'received'")),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    connection_id: Mapped[UUID]
    transaction_id: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    currency: Mapped[str]
    account_reference: Mapped[str]  # What the payer typed, such as an invoice number
    paid_at: Mapped[datetime] = mapped_column(TZ)
    status: Mapped[str]
    problem: Mapped[str | None]
    payment_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decision_note: Mapped[str | None]
