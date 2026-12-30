"""Payments of customers that a provider reports.

The address of a connection is public, so a message counts only with a fresh signature. A message is
stored once per
transaction. The worker then records a payment, but only if the payer named an invoice or order of ours,
and only
while the person who made the connection may still record payments. Everything else waits for a person.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import structlog
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ai.models import PlatformSwitch
from app.core.config import get_settings
from app.core.db import uow
from app.core.errors import (
    AppError,
    Conflict,
    NotFound,
    ServiceUnavailable,
    Unauthenticated,
    Unprocessable,
)
from app.core.outbox import publish
from app.domains.accounting.lookup import money_account
from app.domains.audit import service as audit
from app.domains.connections.fiscal import sandbox_allowed
from app.domains.connections.models import PaymentConnection, PaymentNotice
from app.domains.connections.schemas import ConnectionIn, SimulateIn
from app.domains.sales import billing
from app.domains.sales.models import Invoice, SalesOrder
from app.domains.sales.schemas import AllocationIn, CustomerPaymentIn
from app.domains.tenancy.models import Subscription
from app.integrations import payments
from app.security import crypto
from app.security.authz import TenantContext, resolve
from app.security.sessions import Principal

log = structlog.get_logger(__name__)
MAX_CONNECTIONS = 10


def _audit(
    ctx: TenantContext, action: str, id_: UUID, changes: dict[str, object], reason: str | None = None
) -> None:
    kind = action.split(".")[0]
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, action, target=(kind, id_), changes=changes, reason=reason
    )


def create(ctx: TenantContext, body: ConnectionIn) -> tuple[PaymentConnection, str]:
    if not sandbox_allowed():
        raise Conflict("No payment provider is available yet", code="provider_not_available")
    if body.money_account_id:
        money_account(ctx, body.money_account_id)
    count = (
        select(func.count())
        .select_from(PaymentConnection)
        .where(PaymentConnection.tenant_id == ctx.tenant_id)
    )
    if ctx.db.execute(count).scalar_one() >= MAX_CONNECTIONS:
        raise Conflict("There are too many connections", code="too_many_connections")
    secret = crypto.new_token()
    row = PaymentConnection(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        provider="sandbox",
        secret=crypto.encrypt(secret),
        is_active=True,
        created_by=ctx.user_id,
        **body.model_dump(),
    )
    ctx.db.add(row)
    ctx.db.flush()
    ctx.db.refresh(row)
    _audit(ctx, "payment_connection.created", row.id, {"name": row.name, "provider": row.provider})
    return row, secret


def get(ctx: TenantContext, connection_id: UUID) -> PaymentConnection:
    row = ctx.db.execute(
        select(PaymentConnection).where(
            PaymentConnection.tenant_id == ctx.tenant_id, PaymentConnection.id == connection_id
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Connection not found", code="connection_not_found")
    return row


def close(ctx: TenantContext, connection_id: UUID, reason: str) -> None:
    """For good. A new one gets a new secret."""
    row = get(ctx, connection_id)
    if not row.is_active:
        raise Conflict("This connection is closed already", code="invalid_transition")
    row.is_active = False
    ctx.db.flush()
    _audit(ctx, "payment_connection.closed", row.id, {"name": row.name}, reason)


def address(row: PaymentConnection) -> str:
    return f"{get_settings().public_web_url}/api/v1/webhooks/payments/{row.tenant_id}/{row.id}"


# --- Messages -------------------------------------------------------------------------------------------


def receive(tenant_id: UUID, connection_id: UUID, body: bytes, signature: str) -> None:
    """The same answer for an unknown address, a closed connection and a wrong signature."""
    refused = Unauthenticated("The signature is not valid", code="invalid_signature")
    with uow("app", tenant_id=tenant_id) as db:
        row = db.execute(
            select(PaymentConnection).where(
                PaymentConnection.tenant_id == tenant_id, PaymentConnection.id == connection_id
            )
        ).scalar_one_or_none()
        # Without a connection the work is the same, so that the time does not tell.
        secret = crypto.decrypt(row.secret) if row else crypto.new_token()
        genuine = payments.verify(secret, body, signature, datetime.now(UTC))
        if row is None or not genuine or not row.is_active:
            raise refused
        switch = db.get(PlatformSwitch, "payments")
        off = db.execute(
            select(Subscription.modules_off).where(Subscription.tenant_id == tenant_id)
        ).scalar_one()
        if (switch and not switch.enabled) or "connections" in off:
            # The provider tries again later
            raise ServiceUnavailable()
        try:
            notice = payments.Notice.model_validate_json(body)
        except ValidationError as exc:
            raise Unprocessable("The message is not of the agreed form", code="invalid_message") from exc
        store(db, row, notice)


def store(db: Session, row: PaymentConnection, notice: payments.Notice) -> None:
    new = db.execute(
        insert(PaymentNotice)
        .values(
            id=uuid4(),
            tenant_id=row.tenant_id,
            connection_id=row.id,
            status="received",
            **notice.model_dump(),
        )
        .on_conflict_do_nothing(index_elements=["tenant_id", "connection_id", "transaction_id"])
        .returning(PaymentNotice.id)
    ).scalar_one_or_none()
    if new:
        publish(db, "payment.notice", row.tenant_id, notice_id=new)


def simulate(ctx: TenantContext, connection_id: UUID, body: SimulateIn) -> None:
    """From here on it goes the way of a real message."""
    row = get(ctx, connection_id)
    if row.provider != "sandbox" or not row.is_active or not sandbox_allowed():
        raise Conflict("Only an open sandbox can be tried", code="invalid_transition")
    notice = payments.Notice(
        transaction_id=f"SANDBOX-{uuid4().hex[:12]}", amount=body.amount, currency=ctx.tenant.base_currency,
        account_reference=body.account_reference, paid_at=datetime.now(UTC),
    )  # fmt: skip
    store(ctx.db, row, notice)


# --- From a message to a payment ------------------------------------------------------------------------


def lock_notice(db: Session, tenant_id: UUID, notice_id: UUID) -> PaymentNotice:
    row = db.execute(
        select(PaymentNotice)
        .where(PaymentNotice.tenant_id == tenant_id, PaymentNotice.id == notice_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Message not found", code="notice_not_found")
    return row


def _named(ctx: TenantContext, reference: str) -> tuple[UUID, Invoice | None] | None:
    """The customer whose invoice or order the payer named."""
    invoice = ctx.db.execute(
        select(Invoice).where(
            Invoice.tenant_id == ctx.tenant_id, func.upper(Invoice.number) == reference.upper()
        )
    ).scalar_one_or_none()
    if invoice:
        return invoice.customer_id, invoice
    order = ctx.db.execute(
        select(SalesOrder.customer_id).where(
            SalesOrder.tenant_id == ctx.tenant_id, func.upper(SalesOrder.number) == reference.upper(),
            SalesOrder.status.in_(("confirmed", "completed")),
        )
    ).scalar_one_or_none()  # fmt: skip
    return (order, None) if order else None


def _record(ctx: TenantContext, notice: PaymentNotice, customer_id: UUID, invoice: Invoice | None) -> None:
    connection = get(ctx, notice.connection_id)
    zone = ZoneInfo(ctx.tenant.timezone)
    day = min(notice.paid_at.astimezone(zone).date(), datetime.now(zone).date())
    first = None
    if invoice and (left := invoice.total - invoice.paid - invoice.credited) > 0:
        first = [AllocationIn(invoice_id=invoice.id, amount=min(left, notice.amount))]
    notice.payment_id = billing.record_payment(
        ctx,
        CustomerPaymentIn(
            customer_id=customer_id, amount=notice.amount, method=connection.method,
            reference=notice.transaction_id, received_on=day, money_account_id=connection.money_account_id,
            note=f"Reported by {connection.name}"[:200], allocations=first,
        ),
    )  # fmt: skip
    notice.status, notice.problem = "recorded", None
    ctx.db.flush()


def handle(tenant_id: UUID, notice_id: UUID) -> None:
    """In the worker. A refusal of our own rules is kept as the reason why a person has to look."""
    problem: str | None = None
    try:
        with uow("app", tenant_id=tenant_id) as db:
            notice = lock_notice(db, tenant_id, notice_id)
            if notice.status != "received":
                return
            owner = db.execute(
                select(PaymentConnection.created_by).where(
                    PaymentConnection.tenant_id == tenant_id, PaymentConnection.id == notice.connection_id
                )
            ).scalar_one()
        with uow("app", tenant_id=tenant_id, user_id=owner) as db:
            ctx = resolve(db, Principal(uuid4(), owner, tenant_id, True, "web", ""))
            ctx.check("receivable:record")
            notice = lock_notice(db, tenant_id, notice_id)
            if notice.status != "received":
                return
            if notice.currency != ctx.tenant.base_currency:
                raise Conflict("Another currency", code="other_currency")
            found = _named(ctx, notice.account_reference)
            if found is None:
                raise Conflict("Unknown reference", code="unknown_reference")
            _record(ctx, notice, *found)
    except AppError as exc:
        problem = exc.code
    if problem:
        with uow("app", tenant_id=tenant_id) as db:
            notice = lock_notice(db, tenant_id, notice_id)
            if notice.status == "received":
                notice.problem = problem


def assign(ctx: TenantContext, notice_id: UUID, customer_id: UUID) -> None:
    """A person says whose money it is."""
    notice = lock_notice(ctx.db, ctx.tenant_id, notice_id)
    if notice.status != "received":
        raise Conflict(f"This message is already {notice.status}", code="invalid_transition")
    if notice.currency != ctx.tenant.base_currency:
        raise Conflict("This money is in another currency", code="other_currency")
    notice.decided_by = ctx.user_id
    _record(ctx, notice, customer_id, None)
    _audit(ctx, "payment_notice.assigned", notice.id, {"transaction": notice.transaction_id})


def ignore(ctx: TenantContext, notice_id: UUID, reason: str) -> None:
    notice = lock_notice(ctx.db, ctx.tenant_id, notice_id)
    if notice.status != "received":
        raise Conflict(f"This message is already {notice.status}", code="invalid_transition")
    notice.status, notice.decided_by, notice.decision_note = "ignored", ctx.user_id, reason
    ctx.db.flush()
    _audit(ctx, "payment_notice.ignored", notice.id, {"transaction": notice.transaction_id}, reason)
