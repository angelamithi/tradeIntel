"""Invoices, credit notes and payments of customers.

- An invoice covers everything that left for an order and was not invoiced. It is never changed or deleted.
- It is corrected by a credit note, which another person approves.
- A payment only records money that arrived. A wrong one is reversed and entered again.
Numbers come from `next_number`, in the same transaction, so a series has no gaps.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, literal, select, union_all

from app.core.errors import Conflict, NotFound, PermissionDenied, Unprocessable
from app.domains.accounting.lookup import money_account
from app.domains.accounting.models import CustomerRefund
from app.domains.connections import fiscal
from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.purchasing.service import next_number
from app.domains.sales import settings
from app.domains.sales.common import (
    ZERO,
    ensure,
    lock_customer,
    lock_order,
    names,
    now,
    order_items,
    progress,
    record,
    settle,
)
from app.domains.sales.models import (
    CreditNote,
    CreditNoteItem,
    CustomerPayment,
    Invoice,
    InvoiceItem,
    PaymentAllocation,
    SalesOrder,
    SalesOrderItem,
)
from app.domains.sales.pricing import Amount, line, part, reduce
from app.domains.sales.schemas import (
    AllocationIn,
    CreditNoteIn,
    CustomerPaymentIn,
    InvoiceIn,
    StatementLine,
    StatementOut,
)
from app.domains.sourcing.service import today
from app.security.authz import TenantContext

# --- Invoices -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Draft:
    due_on: date
    lines: list[tuple[SalesOrderItem, Decimal, str | None, Decimal, Amount, Decimal]]
    """(order line, base units, tax code, tax percent, amount, cost)"""

    @property
    def amount(self) -> Amount:
        return sum((x[4] for x in self.lines), Amount())


def draft(ctx: TenantContext, order: SalesOrder) -> Draft:
    """What an invoice would say now. Prices of the order, taxes of today."""
    items = order_items(ctx, [order.id])
    done = progress(ctx, [order], items)
    items = [i for i in items if done[i.id].to_invoice > 0]
    if not items:
        raise Conflict(
            "There is nothing to invoice. Goods are invoiced after they left", code="nothing_to_invoice"
        )
    taxes = settings.taxes(ctx, {i.variant_id for i in items}, today(ctx))
    lines = []
    for i in items:
        code, percent = taxes[i.variant_id]
        units = done[i.id].to_invoice
        amount = line(
            units / i.units_per_pack,
            i.unit_price,
            i.discount_percent,
            percent,
            includes_tax=order.includes_tax,
        )
        lines.append((i, units, code, percent, amount, done[i.id].cost_left))
    return Draft(today(ctx) + timedelta(days=order.payment_days), lines)


def seller_of(ctx: TenantContext) -> dict[str, Any]:
    s = settings.get_settings(ctx)
    if not s.legal_name:
        raise Conflict("Enter the seller's details in the settings first", code="seller_missing")
    keys = {"legal_name", "address", "tax_pin", "phone", "email", "payment_details", "footer", "charges_tax"}
    return s.model_dump(include=keys)


def buyer_of(ctx: TenantContext, customer: Customer) -> dict[str, Any]:
    terms = settings.get_terms(ctx, customer.id)
    place = ", ".join(x for x in (customer.area, customer.town) if x)
    return {
        "name": terms.billing_name or customer.name,
        "address": terms.billing_address or place,
        "tax_pin": terms.tax_pin,
    }


def issue_invoice(ctx: TenantContext, body: InvoiceIn) -> UUID:
    customer, order = lock_order(ctx, body.order_id)
    ensure(order, "confirmed")
    seller = seller_of(ctx)
    new = draft(ctx, order)
    if new.amount.total != body.total:
        raise Conflict("The amount has changed since you looked. Check it again", code="total_changed")
    label = names(ctx, (x[0].variant_id for x in new.lines))
    invoice = Invoice(
        id=uuid4(), tenant_id=ctx.tenant_id,
        number=next_number(ctx, "invoice", settings.get_settings(ctx).invoice_prefix), order_id=order.id,
        customer_id=customer.id, issued_on=today(ctx), due_on=new.due_on, currency=ctx.tenant.base_currency,
        seller=seller, buyer=buyer_of(ctx, customer), includes_tax=order.includes_tax, net=new.amount.net,
        tax=new.amount.tax, total=new.amount.total, created_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(invoice)
    ctx.db.flush()
    for position, (i, units, code, percent, amount, cost) in enumerate(new.lines):
        ctx.db.add(
            InvoiceItem(
                id=uuid4(),
                tenant_id=ctx.tenant_id,
                invoice_id=invoice.id,
                order_item_id=i.id,
                position=position,
                variant_id=i.variant_id,
                description=f"{label[i.variant_id][0]} ({label[i.variant_id][2]})",
                unit_code=i.unit_code,
                units_per_pack=i.units_per_pack,
                quantity=units,
                unit_price=i.unit_price,
                discount_percent=i.discount_percent,
                tax_code=code,
                tax_percent=percent,
                net=amount.net,
                tax=amount.tax,
                cost=cost,
            )
        )
    customer.last_activity_at = now()
    ctx.db.flush()
    record(
        ctx,
        "invoice.issued",
        "invoice",
        invoice.id,
        {"number": invoice.number, "order": order.number, "total": str(invoice.total)},
    )
    fiscal.enqueue(ctx, invoice)
    for payment in _unused(ctx, customer.id):  # Deposits, the oldest first
        _use(ctx, payment, [invoice], None)
    settle(ctx, order)
    return invoice.id


def get_invoice(ctx: TenantContext, invoice_id: UUID) -> Invoice:
    row = ctx.db.execute(
        select(Invoice)
        .join(Customer, (Customer.tenant_id == Invoice.tenant_id) & (Customer.id == Invoice.customer_id))
        .where(Invoice.tenant_id == ctx.tenant_id, Invoice.id == invoice_id, customers.visible(ctx))
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Invoice not found", code="invoice_not_found")
    return row


def _lock_invoice(ctx: TenantContext, invoice_id: UUID) -> Invoice:
    lock_customer(ctx, get_invoice(ctx, invoice_id).customer_id)
    return get_invoice(ctx, invoice_id)


def set_fiscal_reference(ctx: TenantContext, row: Invoice | CreditNote, reference: str) -> None:
    model = type(row)
    if row.number is None:
        raise Conflict("This credit note was not issued", code="invalid_transition")
    taken = select(model.id).where(
        model.tenant_id == ctx.tenant_id, model.fiscal_reference == reference, model.id != row.id
    )
    if ctx.db.execute(taken).first():
        raise Conflict("Another document already has this reference", code="reference_used")
    before, row.fiscal_reference = row.fiscal_reference, reference
    ctx.db.flush()
    kind = "invoice" if isinstance(row, Invoice) else "credit_note"
    record(
        ctx, f"{kind}.reference_set", kind, row.id, {"number": row.number, "reference": [before, reference]}
    )


# --- Credit notes ---------------------------------------------------------------------------------------


@dataclass
class Left:
    """Of one invoice line, what no credit note took."""

    quantity: Decimal
    amount: Amount


def invoice_items(ctx: TenantContext, invoice_id: UUID) -> list[InvoiceItem]:
    return list(
        ctx.db.execute(
            select(InvoiceItem)
            .where(InvoiceItem.tenant_id == ctx.tenant_id, InvoiceItem.invoice_id == invoice_id)
            .order_by(InvoiceItem.position)
        ).scalars()
    )


def left_of(ctx: TenantContext, items: Sequence[InvoiceItem]) -> dict[UUID, Left]:
    """What waits for approval counts as credited, so the same goods are not credited twice."""
    out = {i.id: Left(i.quantity, Amount(i.net, i.tax)) for i in items}
    for id_, quantity, net, tax in ctx.db.execute(
        select(
            CreditNoteItem.invoice_item_id, CreditNoteItem.quantity, CreditNoteItem.net, CreditNoteItem.tax
        )
        .join(
            CreditNote,
            (CreditNote.tenant_id == CreditNoteItem.tenant_id)
            & (CreditNote.id == CreditNoteItem.credit_note_id),
        )
        .where(
            CreditNoteItem.tenant_id == ctx.tenant_id,
            CreditNoteItem.invoice_item_id.in_(out),
            CreditNote.status != "rejected",
        )
    ):
        out[id_].quantity -= quantity
        out[id_].amount -= Amount(net, tax)
    return out


def request_credit(ctx: TenantContext, body: CreditNoteIn) -> UUID:
    invoice = _lock_invoice(ctx, body.invoice_id)
    left = left_of(ctx, invoice_items(ctx, invoice.id))
    if {p.invoice_item_id for p in body.items} - left.keys():
        raise NotFound("Invoice line not found", code="invoice_line_not_found")
    rows, total = [], Amount()
    for p in body.items:
        rest = left[p.invoice_item_id]
        if p.quantity is not None:
            if p.quantity > rest.quantity:
                raise Conflict(
                    f"Only {rest.quantity.normalize():f} of this line can be credited",
                    code="too_much_credited",
                )
            quantity, amount = p.quantity, part(rest.amount, p.quantity, rest.quantity)
        else:
            assert p.amount is not None  # noqa: S101  # nosec B101
            if p.amount > rest.amount.total:
                raise Conflict(
                    f"Only {rest.amount.total} of this line can be credited", code="too_much_credited"
                )
            quantity, amount = ZERO, reduce(rest.amount, p.amount)
        rows.append((p.invoice_item_id, quantity, amount))
        total += amount
    if total.total <= 0:
        raise Conflict("Nothing of this is left to credit", code="nothing_to_credit")
    note = CreditNote(
        id=uuid4(), tenant_id=ctx.tenant_id, invoice_id=invoice.id, customer_id=invoice.customer_id,
        status="submitted", reason=body.reason, net=total.net, tax=total.tax, total=total.total,
        created_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(note)
    ctx.db.flush()
    ctx.db.add_all(
        CreditNoteItem(
            id=uuid4(),
            tenant_id=ctx.tenant_id,
            credit_note_id=note.id,
            invoice_item_id=id_,
            quantity=quantity,
            net=amount.net,
            tax=amount.tax,
        )
        for id_, quantity, amount in rows
    )
    ctx.db.flush()
    record(
        ctx, "credit_note.submitted", "credit_note", note.id,
        {"invoice": invoice.number, "total": str(note.total)}, body.reason,
    )  # fmt: skip
    return note.id


def get_credit_note(ctx: TenantContext, note_id: UUID) -> CreditNote:
    row = ctx.db.execute(
        select(CreditNote)
        .join(
            Customer, (Customer.tenant_id == CreditNote.tenant_id) & (Customer.id == CreditNote.customer_id)
        )
        .where(CreditNote.tenant_id == ctx.tenant_id, CreditNote.id == note_id, customers.visible(ctx))
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Credit note not found", code="credit_note_not_found")
    return row


def decide_credit(ctx: TenantContext, note_id: UUID, *, approve: bool, note: str) -> None:
    lock_customer(ctx, get_credit_note(ctx, note_id).customer_id)
    row = get_credit_note(ctx, note_id)
    ensure(row, "submitted")
    if row.created_by == ctx.user_id:
        raise PermissionDenied("Somebody else has to decide about this credit note", code="self_approval")
    if not approve and not note:
        raise Unprocessable("Give a reason", code="reason_required")
    row.decided_by, row.decision_note = ctx.user_id, note or None
    if not approve:
        row.status = "rejected"
        ctx.db.flush()
        record(ctx, "credit_note.rejected", "credit_note", row.id, {"total": str(row.total)}, note)
        return
    invoice = get_invoice(ctx, row.invoice_id)
    too_much = row.total - (invoice.total - invoice.paid - invoice.credited)
    if too_much > 0:
        _free(ctx, invoice, too_much)
    number = next_number(ctx, "credit_note", settings.get_settings(ctx).credit_prefix)
    invoice.credited += row.total
    row.status, row.issued_on, row.number = "issued", today(ctx), number
    ctx.db.flush()
    fiscal.enqueue(ctx, row)
    record(
        ctx, "credit_note.issued", "credit_note", row.id,
        {"number": row.number, "invoice": invoice.number, "total": str(row.total)}, note,
    )  # fmt: skip


# --- Payments -------------------------------------------------------------------------------------------


def _open_invoices(ctx: TenantContext, customer_id: UUID) -> list[Invoice]:
    return list(
        ctx.db.execute(
            select(Invoice)
            .where(
                Invoice.tenant_id == ctx.tenant_id,
                Invoice.customer_id == customer_id,
                Invoice.paid + Invoice.credited < Invoice.total,
            )
            .order_by(Invoice.due_on, Invoice.created_at, Invoice.id)
            .execution_options(populate_existing=True)
        ).scalars()
    )


def _unused(ctx: TenantContext, customer_id: UUID) -> list[CustomerPayment]:
    return list(
        ctx.db.execute(
            select(CustomerPayment)
            .where(
                CustomerPayment.tenant_id == ctx.tenant_id,
                CustomerPayment.customer_id == customer_id,
                CustomerPayment.reversed_at.is_(None),
                CustomerPayment.allocated + CustomerPayment.refunded < CustomerPayment.amount,
            )
            .order_by(CustomerPayment.received_on, CustomerPayment.created_at, CustomerPayment.id)
            .execution_options(populate_existing=True)
        ).scalars()
    )


def _allocate(ctx: TenantContext, payment: CustomerPayment, invoice: Invoice, amount: Decimal) -> None:
    payment.allocated += amount
    invoice.paid += amount
    ctx.db.add(
        PaymentAllocation(
            id=uuid4(), tenant_id=ctx.tenant_id, payment_id=payment.id, invoice_id=invoice.id, amount=amount,
            created_by=ctx.user_id,
        )
    )  # fmt: skip
    ctx.db.flush()


def _use(
    ctx: TenantContext,
    payment: CustomerPayment,
    invoices: Sequence[Invoice],
    wanted: Sequence[AllocationIn] | None,
) -> None:
    """`invoices` are open ones of the same customer. Without a choice, the first one first."""
    if wanted is None:
        for invoice in invoices:
            amount = min(
                payment.amount - payment.allocated - payment.refunded,
                invoice.total - invoice.paid - invoice.credited,
            )
            if amount > 0:
                _allocate(ctx, payment, invoice, amount)
        return
    known = {i.id: i for i in invoices}
    for a in wanted:
        if a.invoice_id not in known:
            raise Unprocessable("This is not an open invoice of this customer", code="invoice_not_open")
        invoice = known[a.invoice_id]
        if a.amount > invoice.total - invoice.paid - invoice.credited:
            raise Conflict(f"This is more than what is open on {invoice.number}", code="over_allocated")
        if a.amount > payment.amount - payment.allocated - payment.refunded:
            raise Conflict("This is more than what was paid", code="over_allocated")
        _allocate(ctx, payment, invoice, a.amount)


def _free(ctx: TenantContext, invoice: Invoice, amount: Decimal) -> None:
    """Take payments off an invoice, the latest first. The money stays on the customer's account."""
    rows = ctx.db.execute(
        select(PaymentAllocation, CustomerPayment)
        .join(
            CustomerPayment,
            (CustomerPayment.tenant_id == PaymentAllocation.tenant_id)
            & (CustomerPayment.id == PaymentAllocation.payment_id),
        )
        .where(
            PaymentAllocation.tenant_id == ctx.tenant_id,
            PaymentAllocation.invoice_id == invoice.id,
            PaymentAllocation.ended_at.is_(None),
        )
        .order_by(PaymentAllocation.created_at.desc(), PaymentAllocation.id)
        .execution_options(populate_existing=True)
    ).all()
    for allocation, payment in rows:
        if amount <= 0:
            break
        take = min(amount, allocation.amount)
        allocation.ended_at = now()
        payment.allocated -= allocation.amount
        invoice.paid -= allocation.amount
        ctx.db.flush()
        if allocation.amount > take:
            _allocate(ctx, payment, invoice, allocation.amount - take)
        amount -= take


def record_payment(ctx: TenantContext, body: CustomerPaymentIn) -> UUID:
    customers.get_customer(ctx, body.customer_id)
    customer = lock_customer(ctx, body.customer_id)
    if body.received_on > today(ctx):
        raise Unprocessable("The date is in the future", code="future_date")
    if body.money_account_id:
        money_account(ctx, body.money_account_id)
    if body.reference:
        known = ctx.db.execute(
            select(CustomerPayment.number).where(
                CustomerPayment.tenant_id == ctx.tenant_id,
                CustomerPayment.method == body.method,
                func.upper(CustomerPayment.reference) == body.reference,
                CustomerPayment.reversed_at.is_(None),
            )
        ).scalar_one_or_none()
        if known:
            raise Conflict(f"This reference was already recorded as {known}", code="duplicate_payment")
    row = CustomerPayment(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "RCT"), created_by=ctx.user_id,
        allocated=ZERO, **body.model_dump(exclude={"allocations"}),
    )  # fmt: skip
    ctx.db.add(row)
    customer.last_activity_at = now()
    ctx.db.flush()
    _use(ctx, row, _open_invoices(ctx, customer.id), body.allocations)
    record(
        ctx, "customer_payment.recorded", "customer_payment", row.id,
        {"number": row.number, "method": row.method, "amount": str(row.amount)},
    )  # fmt: skip
    return row.id


def get_payment(ctx: TenantContext, payment_id: UUID) -> CustomerPayment:
    row = ctx.db.execute(
        select(CustomerPayment)
        .join(
            Customer,
            (Customer.tenant_id == CustomerPayment.tenant_id) & (Customer.id == CustomerPayment.customer_id),
        )
        .where(
            CustomerPayment.tenant_id == ctx.tenant_id,
            CustomerPayment.id == payment_id,
            customers.visible(ctx),
        )
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Payment not found", code="payment_not_found")
    return row


def _lock_payment(ctx: TenantContext, payment_id: UUID) -> CustomerPayment:
    lock_customer(ctx, get_payment(ctx, payment_id).customer_id)
    row = get_payment(ctx, payment_id)
    if row.reversed_at:
        raise Conflict("This payment was reversed", code="invalid_transition")
    return row


def allocate_payment(ctx: TenantContext, payment_id: UUID, wanted: Sequence[AllocationIn] | None) -> None:
    row = _lock_payment(ctx, payment_id)
    before = row.allocated
    _use(ctx, row, _open_invoices(ctx, row.customer_id), wanted)
    if row.allocated == before:
        raise Conflict("There is nothing to settle with this payment", code="nothing_to_allocate")
    record(
        ctx, "customer_payment.allocated", "customer_payment", row.id,
        {"number": row.number, "amount": str(row.allocated - before)},
    )  # fmt: skip


def reverse_payment(ctx: TenantContext, payment_id: UUID, reason: str) -> None:
    row = _lock_payment(ctx, payment_id)
    if row.refunded:
        raise Conflict("Some of this money was paid back", code="payment_refunded")
    for allocation in ctx.db.execute(
        select(PaymentAllocation).where(
            PaymentAllocation.tenant_id == ctx.tenant_id,
            PaymentAllocation.payment_id == row.id,
            PaymentAllocation.ended_at.is_(None),
        )
    ).scalars():
        get_invoice(ctx, allocation.invoice_id).paid -= allocation.amount
        allocation.ended_at = now()
    row.allocated, row.reversed_at, row.reversed_by, row.reversal_reason = ZERO, now(), ctx.user_id, reason
    ctx.db.flush()
    record(
        ctx, "customer_payment.reversed", "customer_payment", row.id,
        {"number": row.number, "amount": str(row.amount)}, reason,
    )  # fmt: skip


# --- Statement ------------------------------------------------------------------------------------------

MAX_LINES = 1000


def statement(ctx: TenantContext, customer_id: UUID, from_day: date, to_day: date) -> StatementOut:
    customer = customers.get_customer(ctx, customer_id)
    if not from_day <= to_day <= from_day + timedelta(days=366 * 2):
        raise Unprocessable("Choose a period of up to two years", code="invalid_period")
    reversed_on = func.date(func.timezone(ZoneInfo(ctx.tenant.timezone).key, CustomerPayment.reversed_at))
    parts: list[Any] = [
        select(
            Invoice.issued_on.label("day"),
            Invoice.created_at.label("at"),
            literal("invoice").label("kind"),
            Invoice.number.label("number"),
            Invoice.id.label("id"),
            Invoice.total.label("amount"),
        ).where(Invoice.tenant_id == ctx.tenant_id, Invoice.customer_id == customer_id),
        select(
            CreditNote.issued_on,
            CreditNote.created_at,
            literal("credit_note"),
            CreditNote.number,
            CreditNote.id,
            -CreditNote.total,
        ).where(
            CreditNote.tenant_id == ctx.tenant_id,
            CreditNote.customer_id == customer_id,
            CreditNote.status == "issued",
        ),
        select(
            CustomerPayment.received_on,
            CustomerPayment.created_at,
            literal("payment"),
            CustomerPayment.number,
            CustomerPayment.id,
            -CustomerPayment.amount,
        ).where(CustomerPayment.tenant_id == ctx.tenant_id, CustomerPayment.customer_id == customer_id),
        select(
            reversed_on,
            CustomerPayment.reversed_at,
            literal("reversal"),
            CustomerPayment.number,
            CustomerPayment.id,
            CustomerPayment.amount,
        ).where(
            CustomerPayment.tenant_id == ctx.tenant_id,
            CustomerPayment.customer_id == customer_id,
            CustomerPayment.reversed_at.is_not(None),
        ),
        select(
            CustomerRefund.paid_on,
            CustomerRefund.created_at,
            literal("refund"),
            CustomerRefund.number,
            CustomerRefund.id,
            CustomerRefund.amount,
        ).where(
            CustomerRefund.tenant_id == ctx.tenant_id,
            CustomerRefund.customer_id == customer_id,
            CustomerRefund.status == "approved",
        ),
    ]
    every = union_all(*parts).subquery()
    opening = ctx.db.execute(
        select(func.coalesce(func.sum(every.c.amount), 0)).where(every.c.day < from_day)
    ).scalar_one()
    rows = ctx.db.execute(
        select(every)
        .where(every.c.day.between(from_day, to_day))
        .order_by(every.c.day, every.c.at, every.c.number)
        .limit(MAX_LINES + 1)
    ).all()
    if len(rows) > MAX_LINES:
        raise Unprocessable("This period has too many lines. Choose a shorter one", code="period_too_long")
    balance, lines = opening, []
    for r in rows:
        balance += r.amount
        lines.append(
            StatementLine(day=r.day, kind=r.kind, number=r.number, id=r.id, amount=r.amount, balance=balance)
        )
    return StatementOut(
        customer_name=customer.name,
        currency=ctx.tenant.base_currency,
        from_day=from_day,
        to_day=to_day,
        opening=opening,
        closing=balance,
        lines=lines,
    )


def ageing(ctx: TenantContext) -> list[dict[str, Any]]:
    """Open invoices by days after they were due, and payments that are not used yet. At most 500
    customers."""
    left, late = Invoice.total - Invoice.paid - Invoice.credited, today(ctx) - Invoice.due_on

    def between(low: int, high: int | None) -> Any:
        fits = late >= low if high is None else late.between(low, high)
        return func.coalesce(func.sum(case((fits, left), else_=0)), 0)

    open_ = (
        select(
            Invoice.customer_id, func.sum(left).label("total"),
            func.coalesce(func.sum(case((late <= 0, left), else_=0)), 0).label("not_due"),
            between(1, 30).label("days_1_30"), between(31, 60).label("days_31_60"),
            between(61, 90).label("days_61_90"), between(91, None).label("days_over_90"),
        )
        .where(Invoice.tenant_id == ctx.tenant_id, Invoice.paid + Invoice.credited < Invoice.total)
        .group_by(Invoice.customer_id)
        .subquery()
    )  # fmt: skip
    paid = (
        select(
            CustomerPayment.customer_id,
            func.sum(CustomerPayment.amount - CustomerPayment.allocated - CustomerPayment.refunded).label(
                "unallocated"
            ),
        )
        .where(
            CustomerPayment.tenant_id == ctx.tenant_id,
            CustomerPayment.reversed_at.is_(None),
            CustomerPayment.allocated + CustomerPayment.refunded < CustomerPayment.amount,
        )
        .group_by(CustomerPayment.customer_id)
        .subquery()
    )
    columns = ("not_due", "days_1_30", "days_31_60", "days_61_90", "days_over_90", "total")
    rows = ctx.db.execute(
        select(
            Customer.id.label("customer_id"), Customer.name.label("customer_name"),
            *(func.coalesce(open_.c[c], 0).label(c) for c in columns),
            func.coalesce(paid.c.unallocated, 0).label("unallocated"),
        )
        .outerjoin(open_, open_.c.customer_id == Customer.id)
        .outerjoin(paid, paid.c.customer_id == Customer.id)
        .where(
            Customer.tenant_id == ctx.tenant_id, customers.visible(ctx),
            open_.c.total.is_not(None) | paid.c.unallocated.is_not(None),
        )
        .order_by(func.coalesce(open_.c.total, 0).desc(), Customer.name, Customer.id)
        .limit(500)
    )  # fmt: skip
    return [dict(r._mapping) for r in rows]
