"""Accounts, months, journals by hand, expenses, what is paid for them, and refunds.

Whoever enters something that costs money or changes the books never approves it. Posting itself is in `posting.py`.
Lock order: customer or expense or shipment first, `lock_settings` last.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import Conflict, NotFound, PermissionDenied, Unprocessable
from app.domains.accounting import posting
from app.domains.accounting.chart import CHART
from app.domains.accounting.lookup import get_account, money_account
from app.domains.accounting.models import (
    Account,
    AccountingSettings,
    CustomerRefund,
    Disbursement,
    Expense,
    FiscalPeriod,
    JournalEntry,
    JournalLine,
    ManualJournal,
)
from app.domains.accounting.posting import lock_settings, money
from app.domains.accounting.schemas import (
    AccountIn,
    AccountPatch,
    BooksOut,
    DisbursementIn,
    ExpenseIn,
    JournalIn,
    RefundIn,
    StartIn,
    Waiting,
)
from app.domains.audit import service as audit
from app.domains.catalogue import service as catalogue
from app.domains.customers import service as customers
from app.domains.imports import service as imports
from app.domains.imports.models import CostComponent
from app.domains.purchasing.service import next_number
from app.domains.sales import billing
from app.domains.sales.common import lock_customer
from app.domains.sourcing.service import today
from app.domains.tenancy.models import Branch
from app.domains.tenancy.service import apply_changes
from app.security.authz import TenantContext


def now() -> datetime:
    return datetime.now(UTC)


def record(
    ctx: TenantContext, action: str, kind: str, id_: UUID, changes: dict[str, Any], reason: str | None = None
) -> None:
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, action, target=(kind, id_), changes=changes, reason=reason or None
    )


# --- The books ------------------------------------------------------------------------------------------


def get_books(ctx: TenantContext) -> BooksOut:
    row = ctx.db.get(AccountingSettings, ctx.tenant_id, populate_existing=True)
    if row is None:
        return BooksOut(started=False)
    return BooksOut(
        started=True, year_starts_in=row.year_starts_in, posted_until=row.posted_until,
        waiting=[Waiting(**w) for w in row.waiting], open_from=posting.open_from(ctx),
    )  # fmt: skip


def start(ctx: TenantContext, body: StartIn) -> None:
    """Create the accounts. Everything recorded so far is posted next."""
    stmt = insert(AccountingSettings).values(
        tenant_id=ctx.tenant_id, year_starts_in=body.year_starts_in, started_by=ctx.user_id
    )
    if ctx.db.execute(stmt.on_conflict_do_nothing().returning(AccountingSettings.tenant_id)).first() is None:
        raise Conflict("The books were started already", code="accounting_started")
    ctx.db.add_all(
        Account(
            id=uuid4(), tenant_id=ctx.tenant_id, code=a.code, name=a.name, type=a.type, role=a.role,
            is_money=a.money, is_control=a.control,
        )
        for a in CHART
    )  # fmt: skip
    ctx.db.flush()
    record(ctx, "accounting.started", "tenant", ctx.tenant_id, body.model_dump())


def create_account(ctx: TenantContext, body: AccountIn) -> Account:
    lock_settings(ctx)
    taken = select(Account.id).where(Account.tenant_id == ctx.tenant_id, Account.code == body.code)
    if ctx.db.execute(taken).first():
        raise Conflict("This number is already used", code="code_taken")
    row = Account(id=uuid4(), tenant_id=ctx.tenant_id, role=None, is_control=False, **body.model_dump())
    ctx.db.add(row)
    ctx.db.flush()
    record(ctx, "account.created", "account", row.id, body.model_dump())
    return row


def update_account(ctx: TenantContext, account_id: UUID, body: AccountPatch) -> Account:
    row = get_account(ctx, account_id, lock=True)
    values = body.model_dump(exclude_unset=True, exclude_none=True)
    if values.get("is_active") is False:
        if row.role:
            raise Conflict("The software needs this account", code="account_needed")
        balance = select(func.sum(JournalLine.debit - JournalLine.credit)).where(
            JournalLine.tenant_id == ctx.tenant_id, JournalLine.account_id == row.id
        )
        if ctx.db.execute(balance).scalar_one():
            raise Conflict("This account still has a balance", code="account_has_balance")
    if diff := apply_changes(row, values):
        ctx.db.flush()
        record(ctx, "account.updated", "account", row.id, {"code": row.code, **diff})
    return row


# --- Months ---------------------------------------------------------------------------------------------


def first_month(ctx: TenantContext) -> date:
    day = ctx.db.execute(
        select(func.min(JournalEntry.posted_on)).where(JournalEntry.tenant_id == ctx.tenant_id)
    ).scalar_one()
    return (day or today(ctx)).replace(day=1)


def next_month(day: date) -> date:
    return (day.replace(day=1) + timedelta(days=32)).replace(day=1)


def to_close(ctx: TenantContext) -> date:
    """The oldest open month."""
    return posting.open_from(ctx) or first_month(ctx)


def close_month(ctx: TenantContext, month: date) -> None:
    """Nothing can be posted into a closed month. Later records of it are posted on the first open day."""
    lock_settings(ctx)
    posting.post_all(ctx)
    if month != to_close(ctx):
        raise Conflict("Close the months in their order", code="month_out_of_order")
    end = next_month(month)
    if end > today(ctx):
        raise Conflict("This month is not over", code="month_not_over")
    if get_books(ctx).waiting:
        raise Conflict("Some records cannot be posted yet", code="records_waiting")
    for model, day in ((Expense, Expense.expense_on), (ManualJournal, ManualJournal.entry_on),
                       (CustomerRefund, CustomerRefund.paid_on)):  # fmt: skip
        open_ = select(model.id).where(
            model.tenant_id == ctx.tenant_id, model.status == "submitted", day < end
        )
        if ctx.db.execute(open_.limit(1)).first():
            raise Conflict("Something of this month still waits for approval", code="undecided_records")
    _set_month(ctx, month, "closed", None)


def reopen_month(ctx: TenantContext, month: date, reason: str) -> None:
    lock_settings(ctx)
    first_open = posting.open_from(ctx)
    if first_open is None or next_month(month) != first_open or month.day != 1:
        raise Conflict("Only the month that was closed last can be opened again", code="month_out_of_order")
    _set_month(ctx, month, "open", reason)


def _set_month(ctx: TenantContext, month: date, status: str, reason: str | None) -> None:
    values = {"status": status, "changed_by": ctx.user_id, "changed_at": now(), "reason": reason}
    ctx.db.execute(
        insert(FiscalPeriod)
        .values(tenant_id=ctx.tenant_id, month=month, **values)
        .on_conflict_do_update(index_elements=["tenant_id", "month"], set_=values)
    )
    action = "month.closed" if status == "closed" else "month.reopened"
    record(ctx, action, "tenant", ctx.tenant_id, {"month": month.strftime("%Y-%m")}, reason)


# --- Journals by hand -----------------------------------------------------------------------------------


def _not_future(ctx: TenantContext, day: date) -> None:
    if day > today(ctx):
        raise Unprocessable("The date is in the future", code="future_date")


def _branch(ctx: TenantContext, branch_id: UUID | None) -> None:
    if branch_id is None:
        return
    known = select(Branch.id).where(Branch.tenant_id == ctx.tenant_id, Branch.id == branch_id)
    if not ctx.db.execute(known).first():
        raise NotFound("Branch not found", code="branch_not_found")


def propose(ctx: TenantContext, body: JournalIn) -> UUID:
    if ctx.db.get(AccountingSettings, ctx.tenant_id) is None:
        raise Conflict("The books were not started yet", code="accounting_not_started")
    _not_future(ctx, body.entry_on)
    for x in body.lines:
        account = get_account(ctx, x.account_id)
        if account.is_control:
            raise Conflict(
                f"{account.name} follows the records of another part. Correct them there",
                code="control_account",
            )
        if not account.is_active:
            raise Conflict(f"{account.name} is no longer used", code="account_inactive")
        _branch(ctx, x.branch_id)
    return _insert_journal(
        ctx, body.entry_on, body.description, [x.model_dump(mode="json") for x in body.lines], None
    )


def _insert_journal(
    ctx: TenantContext, day: date, description: str, lines: Sequence[dict[str, Any]], reverses: UUID | None
) -> UUID:
    row = ManualJournal(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "MJ"), entry_on=day, description=description,
        lines=list(lines), reverses_id=reverses, status="submitted", created_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    record(ctx, "journal.submitted", "journal", row.id, {"number": row.number, "description": description})
    return row.id


def reverse_entry(ctx: TenantContext, entry_id: UUID, day: date, reason: str) -> UUID:
    """Proposes the opposite of an entry by hand. Entries from records are corrected at the record."""
    entry = ctx.db.execute(
        select(JournalEntry).where(JournalEntry.tenant_id == ctx.tenant_id, JournalEntry.id == entry_id)
    ).scalar_one_or_none()
    if entry is None:
        raise NotFound("Entry not found", code="entry_not_found")
    if entry.source_kind != "manual":
        raise Conflict("This entry follows a record. Correct the record instead", code="entry_from_record")
    _not_future(ctx, day)
    ctx.db.execute(  # Two people at once: the second waits, then sees the first
        select(ManualJournal.id).where(ManualJournal.id == entry.source_id).with_for_update()
    )
    known = select(ManualJournal.id).where(
        ManualJournal.tenant_id == ctx.tenant_id, ManualJournal.reverses_id == entry.id,
        ManualJournal.status != "rejected",
    )  # fmt: skip
    if ctx.db.execute(known).first():
        raise Conflict("This entry was reversed already", code="already_reversed")
    lines = [
        {
            "account_id": str(x.account_id), "amount": str(x.credit - x.debit),
            "branch_id": str(x.branch_id) if x.branch_id else None,
        }
        for x in ctx.db.execute(
            select(JournalLine).where(JournalLine.tenant_id == ctx.tenant_id, JournalLine.entry_id == entry.id)
        ).scalars()
    ]  # fmt: skip
    return _insert_journal(ctx, day, f"Reverses {entry.source_number}: {reason}"[:200], lines, entry.id)


def _undecided[M: (ManualJournal, Expense, CustomerRefund)](
    ctx: TenantContext, model: type[M], id_: UUID
) -> M:
    row = ctx.db.execute(
        select(model)
        .where(model.tenant_id == ctx.tenant_id, model.id == id_)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Not found", code="record_not_found")
    if row.status != "submitted":
        raise Conflict(f"This is already {row.status}", code="invalid_transition")
    if row.created_by == ctx.user_id:
        raise PermissionDenied("Somebody else has to decide about this", code="self_approval")
    return row


def _decide(ctx: TenantContext, row: Any, kind: str, *, approve: bool, note: str) -> None:
    if not approve and not note:
        raise Unprocessable("Give a reason", code="reason_required")
    row.status = "approved" if approve else "rejected"
    row.decided_by, row.decided_at, row.decision_note = ctx.user_id, now(), note or None
    ctx.db.flush()
    record(ctx, f"{kind}.{row.status}", kind, row.id, {"number": row.number}, note)


def decide_journal(ctx: TenantContext, journal_id: UUID, *, approve: bool, note: str) -> None:
    _decide(ctx, _undecided(ctx, ManualJournal, journal_id), "journal", approve=approve, note=note)


# --- Expenses -------------------------------------------------------------------------------------------


def create_expense(ctx: TenantContext, body: ExpenseIn) -> UUID:
    account = get_account(ctx, body.account_id)
    if (
        account.is_control
        or account.is_money
        or not account.is_active
        or account.type in ("income", "equity")
    ):
        raise Unprocessable("Choose an account for costs", code="not_a_cost_account")
    _not_future(ctx, body.expense_on)
    _branch(ctx, body.branch_id)
    if (body.due_on or body.expense_on) < body.expense_on:
        raise Unprocessable("It cannot be due before it was made", code="due_before_expense")
    if body.reference:
        known = ctx.db.execute(
            select(Expense.number).where(
                Expense.tenant_id == ctx.tenant_id,
                func.lower(Expense.payee) == body.payee.lower(),
                func.upper(Expense.reference) == body.reference.upper(),
                Expense.status.in_(("submitted", "approved")),
            )
        ).scalar_one_or_none()
        if known:
            raise Conflict(f"This bill was already entered as {known}", code="duplicate_expense")
    row = Expense(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "EXP"), status="submitted",
        created_by=ctx.user_id, **{**body.model_dump(), "due_on": body.due_on or body.expense_on},
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    record(
        ctx, "expense.submitted", "expense", row.id, {"number": row.number, "total": str(row.net + row.tax)}
    )
    return row.id


def decide_expense(ctx: TenantContext, expense_id: UUID, *, approve: bool, note: str) -> None:
    _decide(ctx, _undecided(ctx, Expense, expense_id), "expense", approve=approve, note=note)


def lock_expense(ctx: TenantContext, expense_id: UUID) -> Expense:
    row = ctx.db.execute(
        select(Expense)
        .where(Expense.tenant_id == ctx.tenant_id, Expense.id == expense_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Expense not found", code="expense_not_found")
    if row.status != "approved":
        raise Conflict(f"This expense is {row.status}", code="invalid_transition")
    return row


def visible_expense(ctx: TenantContext, expense_id: UUID, *, lock: bool = False) -> Expense:
    """People see their own, those who approve or read the books see all."""
    stmt = select(Expense).where(Expense.tenant_id == ctx.tenant_id, Expense.id == expense_id)
    if not (ctx.grants.has("accounting:read") or ctx.grants.has("expense:approve")):
        stmt = stmt.where(Expense.created_by == ctx.user_id)
    row = ctx.db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
    if row is None:
        raise NotFound("Expense not found", code="expense_not_found")
    return row


def void_expense(ctx: TenantContext, expense_id: UUID, reason: str) -> None:
    row = lock_expense(ctx, expense_id)
    if row.paid:
        raise Conflict("Reverse its payments first", code="expense_paid")
    row.status, row.voided_at, row.decision_note = "voided", now(), reason
    ctx.db.flush()
    record(ctx, "expense.voided", "expense", row.id, {"number": row.number}, reason)


# --- Paying expenses and costs of shipments -------------------------------------------------------------


def _paid_for_cost(ctx: TenantContext, cost_id: UUID) -> tuple[Decimal, Decimal]:
    """In the currency of the cost, and what it settled in the books."""
    amount, settled = ctx.db.execute(
        select(
            func.coalesce(func.sum(Disbursement.amount), 0), func.coalesce(func.sum(Disbursement.settles), 0)
        ).where(
            Disbursement.tenant_id == ctx.tenant_id, Disbursement.cost_id == cost_id, Disbursement.reversed_at.is_(None)
        )
    ).one()  # fmt: skip
    return amount, settled


def _lock_cost(ctx: TenantContext, cost_id: UUID) -> CostComponent:
    cost = ctx.db.execute(
        select(CostComponent).where(CostComponent.tenant_id == ctx.tenant_id, CostComponent.id == cost_id)
    ).scalar_one_or_none()
    if cost is None:
        raise NotFound("Cost not found", code="cost_not_found")
    imports.get_shipment(ctx, cost.shipment_id, lock=True)  # Costs are voided under this lock
    ctx.db.refresh(cost)
    return cost


def pay(ctx: TenantContext, body: DisbursementIn) -> UUID:
    """Records money that was paid. Moves none."""
    _not_future(ctx, body.paid_on)
    money_account(ctx, body.money_account_id)
    rate = Decimal(1)
    if body.expense_id:
        e = lock_expense(ctx, body.expense_id)
        if body.amount > e.net + e.tax - e.paid:
            raise Conflict("This is more than what is still owed", code="overpayment")
        e.paid += body.amount
        settles, currency = body.amount, ctx.tenant.base_currency
    else:
        assert body.cost_id is not None  # noqa: S101  # nosec B101
        c = _lock_cost(ctx, body.cost_id)
        if c.voided_at or c.stage != "actual":
            raise Conflict("Only a real cost that was not voided can be paid", code="invalid_transition")
        paid, settled = _paid_for_cost(ctx, c.id)
        if body.amount > c.amount - paid:
            raise Conflict("This is more than what is still owed", code="overpayment")
        # The last payment settles what is left, so that no cent stays behind.
        whole = body.amount == c.amount - paid
        settles = c.base_amount - settled if whole else money(c.base_amount * body.amount / c.amount)
        currency = c.currency
        if currency != ctx.tenant.base_currency:
            found = body.exchange_rate or catalogue.rate_on(
                ctx.db, ctx.tenant_id, currency, ctx.tenant.base_currency, body.paid_on
            )
            if found is None:
                raise Unprocessable(
                    f"Enter what one {currency} cost on that day", code="exchange_rate_required"
                )
            rate = found
    base = money(body.amount * rate)
    if base <= 0:
        raise Unprocessable("The amount is too small", code="amount_too_small")
    row = Disbursement(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "PAY"), exchange_rate=rate, base_amount=base,
        settles=settles, created_by=ctx.user_id, **body.model_dump(exclude={"exchange_rate"}),
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    record(
        ctx, "disbursement.recorded", "disbursement", row.id,
        {"number": row.number, "amount": str(body.amount), "currency": currency},
    )  # fmt: skip
    return row.id


def get_disbursement(ctx: TenantContext, disbursement_id: UUID) -> Disbursement:
    row = ctx.db.execute(
        select(Disbursement)
        .where(Disbursement.tenant_id == ctx.tenant_id, Disbursement.id == disbursement_id)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Payment not found", code="payment_not_found")
    return row


def reverse_disbursement(ctx: TenantContext, disbursement_id: UUID, reason: str) -> None:
    row = get_disbursement(ctx, disbursement_id)
    if row.expense_id:
        expense = lock_expense(ctx, row.expense_id)
    else:
        assert row.cost_id is not None  # noqa: S101  # nosec B101
        expense = None
        _lock_cost(ctx, row.cost_id)
    row = get_disbursement(ctx, disbursement_id)
    if row.reversed_at:
        raise Conflict("This payment was reversed already", code="invalid_transition")
    if expense:
        expense.paid -= row.amount
    row.reversed_at, row.reversed_by, row.reversal_reason = now(), ctx.user_id, reason
    ctx.db.flush()
    record(ctx, "disbursement.reversed", "disbursement", row.id, {"number": row.number}, reason)


# --- Money back to customers ----------------------------------------------------------------------------


def request_refund(ctx: TenantContext, body: RefundIn) -> UUID:
    payment = billing.get_payment(ctx, body.payment_id)
    lock_customer(ctx, payment.customer_id)
    payment = billing.get_payment(ctx, body.payment_id)
    _not_future(ctx, body.paid_on)
    money_account(ctx, body.money_account_id)
    waiting = ctx.db.execute(
        select(func.coalesce(func.sum(CustomerRefund.amount), 0)).where(
            CustomerRefund.tenant_id == ctx.tenant_id,
            CustomerRefund.payment_id == payment.id,
            CustomerRefund.status == "submitted",
        )
    ).scalar_one()
    if payment.reversed_at or body.amount > payment.amount - payment.allocated - payment.refunded - waiting:
        raise Conflict("Only money that is not used for an invoice can be paid back", code="refund_too_high")
    row = CustomerRefund(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "RFD"), customer_id=payment.customer_id,
        status="submitted", created_by=ctx.user_id, **body.model_dump(),
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    record(
        ctx, "customer_refund.submitted", "customer_refund", row.id,
        {"number": row.number, "payment": payment.number, "amount": str(body.amount)}, body.reason,
    )  # fmt: skip
    return row.id


def decide_refund(ctx: TenantContext, refund_id: UUID, *, approve: bool, note: str) -> None:
    found = ctx.db.execute(
        select(CustomerRefund.customer_id).where(
            CustomerRefund.tenant_id == ctx.tenant_id, CustomerRefund.id == refund_id
        )
    ).scalar_one_or_none()
    if found is not None:
        customers.get_customer(ctx, found)
        lock_customer(ctx, found)
    row = _undecided(ctx, CustomerRefund, refund_id)
    if approve:
        payment = billing.get_payment(ctx, row.payment_id)
        if payment.reversed_at or row.amount > payment.amount - payment.allocated - payment.refunded:
            raise Conflict("This money was used for an invoice meanwhile", code="refund_too_high")
        payment.refunded += row.amount
    _decide(ctx, row, "customer_refund", approve=approve, note=note)
