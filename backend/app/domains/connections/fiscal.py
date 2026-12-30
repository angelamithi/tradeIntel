"""Invoices and credit notes on their way to the tax authority.

A document is queued in the transaction that issues it, and sent by the worker. While the provider answers, no
transaction is open. A sandbox answer is kept here and is never written on the invoice as a reference.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.ai.models import PlatformSwitch
from app.core.config import get_settings
from app.core.db import uow
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.outbox import publish
from app.domains.audit import service as audit
from app.domains.catalogue.models import Variant
from app.domains.connections.models import FiscalCode, FiscalConnection, FiscalSubmission
from app.domains.connections.schemas import FiscalCodeIn, FiscalOut
from app.domains.sales.models import (
    CreditNote,
    CreditNoteItem,
    Invoice,
    InvoiceItem,
    SalesTaxRate,
)
from app.integrations import fiscal
from app.security.authz import TenantContext

log = structlog.get_logger(__name__)


def sandbox_allowed() -> bool:
    """A sandbox in production would look like a connection to the authority or like real money."""
    return get_settings().env != "production"


def get_state(ctx: TenantContext) -> FiscalOut:
    row = ctx.db.get(FiscalConnection, ctx.tenant_id, populate_existing=True)
    codes = _codes(ctx)
    taxes = ctx.db.execute(
        select(SalesTaxRate.code)
        .where(SalesTaxRate.tenant_id == ctx.tenant_id, SalesTaxRate.withdrawn_at.is_(None))
        .distinct()
        .order_by(SalesTaxRate.code)
    ).scalars()
    sold = ctx.db.execute(
        select(Variant.id, Variant.sku)
        .where(
            Variant.tenant_id == ctx.tenant_id,
            Variant.id.in_(select(InvoiceItem.variant_id).where(InvoiceItem.tenant_id == ctx.tenant_id)),
        )
        .order_by(Variant.sku)
    )
    return FiscalOut(
        is_active=bool(row and row.is_active), provider=row.provider if row else None,
        is_sandbox=fiscal.provider(row.provider).is_sandbox if row else True, can_activate=sandbox_allowed(),
        tax_codes={c: codes.get(("tax", c)) for c in taxes},
        products_without_code=[sku for i, sku in sold if ("product", str(i)) not in codes][:100],
    )  # fmt: skip


def _codes(ctx: TenantContext) -> dict[tuple[str, str], str]:
    rows = ctx.db.execute(select(FiscalCode).where(FiscalCode.tenant_id == ctx.tenant_id)).scalars()
    return {(r.kind, r.ref): r.code for r in rows}


def set_active(ctx: TenantContext, active: bool) -> None:
    if active and not sandbox_allowed():
        raise Conflict("No connection to a tax authority is available yet", code="provider_not_available")
    values = {
        "provider": "sandbox",
        "is_active": active,
        "changed_by": ctx.user_id,
        "changed_at": datetime.now(UTC),
    }
    ctx.db.execute(
        insert(FiscalConnection)
        .values(tenant_id=ctx.tenant_id, **values)
        .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
    )
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "fiscal_connection.changed", target=("tenant", ctx.tenant_id),
        changes={"provider": "sandbox", "active": active},
    )  # fmt: skip


def set_code(ctx: TenantContext, body: FiscalCodeIn) -> None:
    if (body.tax_code is None) == (body.variant_id is None):
        raise Unprocessable("Name a tax code or a product", code="one_target")
    if body.variant_id:
        known = select(Variant.id).where(Variant.tenant_id == ctx.tenant_id, Variant.id == body.variant_id)
        if not ctx.db.execute(known).first():
            raise NotFound("Product not found", code="variant_not_found")
        kind, ref = "product", str(body.variant_id)
    else:
        kind, ref = "tax", str(body.tax_code)
        known = select(SalesTaxRate.id).where(
            SalesTaxRate.tenant_id == ctx.tenant_id, SalesTaxRate.code == ref
        )
        if not ctx.db.execute(known).first():
            raise NotFound("Tax code not found", code="unknown_tax_code")
    if body.code is None:
        ctx.db.execute(
            delete(FiscalCode).where(
                FiscalCode.tenant_id == ctx.tenant_id, FiscalCode.kind == kind, FiscalCode.ref == ref
            )
        )
    else:
        ctx.db.execute(
            insert(FiscalCode)
            .values(tenant_id=ctx.tenant_id, kind=kind, ref=ref, code=body.code)
            .on_conflict_do_update(index_elements=["tenant_id", "kind", "ref"], set_={"code": body.code})
        )
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "fiscal_code.changed", target=("tenant", ctx.tenant_id),
        changes={"kind": kind, "ref": ref, "code": body.code},
    )  # fmt: skip


def enqueue(ctx: TenantContext, document: Invoice | CreditNote) -> None:
    """In the transaction that issues the document. Does nothing without an active connection."""
    row = ctx.db.get(FiscalConnection, ctx.tenant_id)
    if row is None or not row.is_active:
        return
    target = "invoice_id" if isinstance(document, Invoice) else "credit_note_id"
    submission = FiscalSubmission(
        id=uuid4(), tenant_id=ctx.tenant_id, document_number=document.number, provider=row.provider,
        is_sandbox=fiscal.provider(row.provider).is_sandbox, status="pending", **{target: document.id},
    )  # fmt: skip
    ctx.db.add(submission)
    ctx.db.flush()
    publish(ctx.db, "fiscal.submit", ctx.tenant_id, submission_id=submission.id)


def send_again(ctx: TenantContext, submission_id: UUID) -> None:
    row = _get(ctx, submission_id)
    if row.status == "accepted":
        raise Conflict("This document was accepted already", code="invalid_transition")
    row.status, row.problem, row.missing = "pending", None, []
    ctx.db.flush()
    publish(ctx.db, "fiscal.submit", ctx.tenant_id, submission_id=row.id)


def _get(ctx: TenantContext, submission_id: UUID) -> FiscalSubmission:
    row = ctx.db.execute(
        select(FiscalSubmission)
        .where(FiscalSubmission.tenant_id == ctx.tenant_id, FiscalSubmission.id == submission_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Submission not found", code="submission_not_found")
    return row


# --- In the worker --------------------------------------------------------------------------------------


def _document(db: Any, row: FiscalSubmission) -> tuple[fiscal.FiscalDocument | None, str | None, list[str]]:
    """(document, problem, what is missing)"""
    t = row.tenant_id
    note = db.get_one(CreditNote, row.credit_note_id) if row.credit_note_id else None
    invoice = db.get_one(Invoice, note.invoice_id if note else row.invoice_id)
    if note:
        first = db.execute(
            select(FiscalSubmission.status).where(
                FiscalSubmission.tenant_id == t, FiscalSubmission.invoice_id == invoice.id
            )
        ).scalar_one_or_none()
        if first != "accepted":
            return None, "invoice_not_accepted", [invoice.number]
    items = db.execute(
        select(InvoiceItem, Variant.sku, Variant.base_unit_code)
        .join(Variant, (Variant.tenant_id == InvoiceItem.tenant_id) & (Variant.id == InvoiceItem.variant_id))
        .where(InvoiceItem.tenant_id == t, InvoiceItem.invoice_id == invoice.id)
        .order_by(InvoiceItem.position)
    ).all()
    credited = {}
    if note:
        credited = {
            c.invoice_item_id: c
            for c in db.execute(
                select(CreditNoteItem).where(
                    CreditNoteItem.tenant_id == t, CreditNoteItem.credit_note_id == note.id
                )
            ).scalars()
        }
        items = [x for x in items if x[0].id in credited]
    codes = {
        (c.kind, c.ref): c.code
        for c in db.execute(select(FiscalCode).where(FiscalCode.tenant_id == t)).scalars()
    }
    missing = set()
    lines = []
    for i, sku, unit in items:
        product, tax = codes.get(("product", str(i.variant_id))), codes.get(("tax", i.tax_code or ""))
        if product is None:
            missing.add(f"product {sku}")
        if tax is None:
            missing.add(f"tax code {i.tax_code or 'none'}")
        part = credited.get(i.id, i)
        lines.append(
            fiscal.FiscalLine(
                item_code=product or "", description=i.description, quantity=part.quantity, unit=unit,
                tax_code=tax or "", tax_percent=i.tax_percent, net=part.net, tax=part.tax,
            )
        )  # fmt: skip
    if not invoice.seller.get("tax_pin"):
        missing.add("tax number of the seller")
    if missing:
        return None, "codes_missing", sorted(missing)
    whole = note or invoice
    return (
        fiscal.FiscalDocument(
            kind="credit_note" if note else "invoice",
            number=whole.number,
            original=invoice.number if note else None,
            issued_on=whole.issued_on.isoformat(),
            seller_pin=invoice.seller["tax_pin"],
            buyer_pin=invoice.buyer.get("tax_pin", ""),
            currency=invoice.currency,
            net=Decimal(whole.net),
            tax=Decimal(whole.tax),
            lines=tuple(lines),
        ),
        None,
        [],
    )


def submit(tenant_id: UUID, submission_id: UUID) -> None:
    """Safe to repeat. `Unreachable` leaves it pending, and the outbox tries again."""
    with uow("app", tenant_id=tenant_id) as db:
        row = db.get_one(FiscalSubmission, submission_id, with_for_update=True)
        if row.status != "pending":
            return
        switch = db.get(PlatformSwitch, "fiscal")
        if switch and not switch.enabled:
            raise fiscal.Unreachable  # The outbox tries again later
        row.attempts += 1
        document, problem, missing = _document(db, row)
        if document is None:
            row.status, row.problem, row.missing = "failed", problem, missing
            row.answered_at = datetime.now(UTC)
            return
        name = row.provider
    answer: fiscal.Receipt | None = None
    try:
        answer = fiscal.provider(name).submit(document)
    except fiscal.Refused as exc:
        # Only a short code of our own adapter. What a provider writes may hold anything.
        problem = str(exc)[:60]
    with uow("app", tenant_id=tenant_id) as db:
        row = db.get_one(FiscalSubmission, submission_id, with_for_update=True)
        if row.status != "pending":
            return
        row.answered_at = datetime.now(UTC)
        if answer is None:
            row.status, row.problem = "failed", problem
        else:
            row.status = "accepted"
            row.response = {"reference": answer.reference, "verification_url": answer.verification_url}
            if not row.is_sandbox:
                target: Any = (
                    db.get_one(Invoice, row.invoice_id)
                    if row.invoice_id
                    else db.get_one(CreditNote, row.credit_note_id)
                )
                target.fiscal_reference = answer.reference
        audit.record(
            db, tenant_id, None, f"fiscal_submission.{row.status}", target=("fiscal_submission", row.id),
            changes={"number": row.document_number, "sandbox": row.is_sandbox}, actor_type="system",
        )  # fmt: skip
