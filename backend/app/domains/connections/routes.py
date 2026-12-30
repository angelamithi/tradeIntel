from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select

from app.api.deps import require
from app.core import redis
from app.core.context import client_ip
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.access.schemas import ReasonIn
from app.domains.connections import fiscal, payments
from app.domains.connections.models import FiscalSubmission, PaymentConnection, PaymentNotice
from app.domains.connections.schemas import (
    AssignIn,
    ConnectionCreated,
    ConnectionIn,
    ConnectionOut,
    FiscalCodeIn,
    FiscalOut,
    FiscalSwitchIn,
    NoticeOut,
    SimulateIn,
    SubmissionOut,
)
from app.domains.identity.models import User
from app.domains.sales.models import CustomerPayment
from app.security.authz import TenantContext

router = APIRouter(tags=["connections"])
Paging = Annotated[PageParams, Depends(page_params)]
Manage = Annotated[TenantContext, require("connection:manage")]
Bill = Annotated[TenantContext, require("invoice:issue", "connection:manage")]
Cash = Annotated[TenantContext, require("receivable:record")]


@router.get("/fiscal-connection")
def get_fiscal(ctx: Bill) -> FiscalOut:
    return fiscal.get_state(ctx)


@router.put("/fiscal-connection")
def set_fiscal(body: FiscalSwitchIn, ctx: Manage) -> FiscalOut:
    """Only a sandbox exists. It sends nothing to a tax authority."""
    fiscal.set_active(ctx, body.is_active)
    return fiscal.get_state(ctx)


@router.put("/fiscal-codes", status_code=204)
def set_fiscal_code(body: FiscalCodeIn, ctx: Manage) -> None:
    fiscal.set_code(ctx, body)


def _submission(row: Any) -> SubmissionOut:
    s: FiscalSubmission = row[0]
    return SubmissionOut(
        id=s.id, invoice_id=s.invoice_id, credit_note_id=s.credit_note_id, document_number=s.document_number,
        is_sandbox=s.is_sandbox, status=s.status, attempts=s.attempts, problem=s.problem, missing=s.missing,
        reference=(s.response or {}).get("reference"), created_at=s.created_at, answered_at=s.answered_at,
    )  # fmt: skip


@router.get("/fiscal-submissions")
def list_submissions(ctx: Bill, page: Paging) -> Page[SubmissionOut]:
    stmt = select(FiscalSubmission).where(FiscalSubmission.tenant_id == ctx.tenant_id)
    return paginate(ctx.db, stmt, FiscalSubmission, page, _submission)


@router.post("/fiscal-submissions/{submission_id}/retry", status_code=204)
def retry_submission(submission_id: UUID, ctx: Bill) -> None:
    fiscal.send_again(ctx, submission_id)


def _connection(row: PaymentConnection, author: str) -> dict[str, Any]:
    return {
        "id": row.id, "name": row.name, "provider": row.provider, "is_sandbox": row.provider == "sandbox",
        "method": row.method, "is_active": row.is_active, "created_by_name": author, "created_at": row.created_at,
        "address": payments.address(row),
    }  # fmt: skip


@router.get("/payment-connections")
def list_connections(
    ctx: Annotated[TenantContext, require("connection:manage", "receivable:record")],
) -> list[ConnectionOut]:
    rows = ctx.db.execute(
        select(PaymentConnection, User.full_name)
        .join(User, User.id == PaymentConnection.created_by)
        .where(PaymentConnection.tenant_id == ctx.tenant_id)
        .order_by(PaymentConnection.created_at, PaymentConnection.id)
    )
    return [ConnectionOut(**_connection(c, name)) for c, name in rows]


@router.post("/payment-connections", status_code=201)
def create_connection(body: ConnectionIn, ctx: Manage) -> ConnectionCreated:
    """The secret is in this answer and never again."""
    row, secret = payments.create(ctx, body)
    name = ctx.db.execute(select(User.full_name).where(User.id == ctx.user_id)).scalar_one()
    return ConnectionCreated(**_connection(row, name), secret=secret)


@router.post("/payment-connections/{connection_id}/close", status_code=204)
def close_connection(connection_id: UUID, body: ReasonIn, ctx: Manage) -> None:
    payments.close(ctx, connection_id, body.reason)


@router.post("/payment-connections/{connection_id}/simulate", status_code=204)
def simulate_payment(connection_id: UUID, body: SimulateIn, ctx: Manage) -> None:
    """Sandbox only: a made-up message, as if a customer had paid. Records an ordinary payment, so reverse it."""
    payments.simulate(ctx, connection_id, body)


@router.get("/payment-notices")
def list_notices(ctx: Cash, page: Paging, open_only: bool = False) -> Page[NoticeOut]:
    stmt = (
        select(PaymentNotice, PaymentConnection, CustomerPayment.number)
        .join(
            PaymentConnection,
            (PaymentConnection.tenant_id == PaymentNotice.tenant_id)
            & (PaymentConnection.id == PaymentNotice.connection_id),
        )
        .outerjoin(
            CustomerPayment,
            (CustomerPayment.tenant_id == PaymentNotice.tenant_id)
            & (CustomerPayment.id == PaymentNotice.payment_id),
        )
        .where(PaymentNotice.tenant_id == ctx.tenant_id)
    )
    if open_only:
        stmt = stmt.where(PaymentNotice.status == "received")

    def convert(row: Any) -> NoticeOut:
        n, c, number = row
        return NoticeOut(
            id=n.id, connection_name=c.name, is_sandbox=c.provider == "sandbox", transaction_id=n.transaction_id,
            amount=n.amount, currency=n.currency, account_reference=n.account_reference, paid_at=n.paid_at,
            status=n.status, problem=n.problem, payment_number=number, created_at=n.created_at,
        )  # fmt: skip

    return paginate(ctx.db, stmt, PaymentNotice, page, convert)


@router.post("/payment-notices/{notice_id}/assign", status_code=204)
def assign_notice(notice_id: UUID, body: AssignIn, ctx: Cash) -> None:
    payments.assign(ctx, notice_id, body.customer_id)


@router.post("/payment-notices/{notice_id}/ignore", status_code=204)
def ignore_notice(notice_id: UUID, body: ReasonIn, ctx: Cash) -> None:
    payments.ignore(ctx, notice_id, body.reason)


async def _raw(request: Request) -> bytes:
    return await request.body()


@router.post("/webhooks/payments/{tenant_id}/{connection_id}", tags=["webhooks"])
def payment_webhook(
    tenant_id: UUID,
    connection_id: UUID,
    body: Annotated[bytes, Depends(_raw)],
    x_ti_signature: Annotated[str, Header(max_length=200)] = "",
) -> dict[str, str]:
    """For payment providers. Public, so only a signed message counts. Repeating one changes nothing."""
    redis.enforce_limit(f"throttle:webhook-ip:{client_ip.get()}", limit=600, window=60)
    payments.receive(tenant_id, connection_id, body, x_ti_signature)
    return {"status": "received"}
