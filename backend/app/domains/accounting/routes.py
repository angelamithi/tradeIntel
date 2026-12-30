from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.api.deps import require
from app.core import idempotency
from app.core.errors import NotFound
from app.core.idempotency import RequiredIdempotencyKey
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.access.schemas import ReasonIn
from app.domains.accounting import bank, posting, reports, service
from app.domains.accounting.models import (
    Account,
    CustomerRefund,
    Disbursement,
    Expense,
    FiscalPeriod,
    JournalEntry,
    JournalLine,
    ManualJournal,
)
from app.domains.accounting.schemas import (
    AccountIn,
    AccountPatch,
    BalanceSheetOut,
    BankLineOut,
    BankPosition,
    BooksOut,
    CashFlowOut,
    ControlsOut,
    DisbursementIn,
    DisbursementOut,
    EntryLineOut,
    EntryOut,
    ExpenseIn,
    ExpenseOut,
    ImportOut,
    JournalIn,
    JournalOut,
    LedgerAccountOut,
    LedgerOut,
    MatchIn,
    MonthOut,
    PayableOut,
    ProfitOut,
    RefundIn,
    RefundOut,
    ReverseIn,
    StartIn,
    StatementIn,
    TaxOut,
    TrialOut,
)
from app.domains.audit import service as audit
from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.identity.models import User
from app.domains.imports.models import CostComponent, Shipment
from app.domains.purchasing.schemas import DecisionIn
from app.domains.sales.models import CustomerPayment
from app.domains.sourcing.service import today
from app.domains.tenancy.models import Branch
from app.security.authz import TenantContext

router = APIRouter(tags=["accounting"])
Paging = Annotated[PageParams, Depends(page_params)]
Read = Annotated[TenantContext, require("accounting:read")]
Manage = Annotated[TenantContext, require("accounting:manage")]
Close = Annotated[TenantContext, require("period:close")]
Propose = Annotated[TenantContext, require("journal:create")]
DecideJournal = Annotated[TenantContext, require("journal:approve")]
Spend = Annotated[TenantContext, require("expense:create")]
SeeExpenses = Annotated[TenantContext, require("expense:create", "expense:approve", "accounting:read")]
DecideExpense = Annotated[TenantContext, require("expense:approve")]
Pay = Annotated[TenantContext, require("payment:record")]
Cash = Annotated[TenantContext, require("receivable:record")]
SeeRefunds = Annotated[TenantContext, require("receivable:record", "expense:approve", "accounting:read")]
Bank = Annotated[TenantContext, require("bank:reconcile")]
Day = date | None


def _once[M: BaseModel](
    ctx: TenantContext, response: Response, key: Any, operation: str, body: BaseModel, model: type[M],
    action: Callable[[], M],
) -> M:  # fmt: skip
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation=operation, body=body,
        model=model, action=action,
    )  # fmt: skip


# --- Books ----------------------------------------------------------------------------------------------


@router.get("/accounting")
def get_books(
    ctx: Annotated[
        TenantContext, require("accounting:read", "expense:create", "payment:record", "receivable:record")
    ],
) -> BooksOut:
    return service.get_books(ctx)


@router.post("/accounting/start", status_code=201)
def start_books(body: StartIn, ctx: Manage) -> BooksOut:
    """Creates the accounts. Everything recorded so far is posted by the worker or with `/accounting/post`."""
    service.start(ctx, body)
    return service.get_books(ctx)


@router.post("/accounting/post")
def post_now(ctx: Read) -> BooksOut:
    """The worker does this every minute. A large backlog takes several calls."""
    posting.post_new(ctx)
    return service.get_books(ctx)


@router.get("/accounts")
def list_accounts(
    ctx: Annotated[
        TenantContext, require("accounting:read", "expense:create", "payment:record", "receivable:record")
    ],
) -> list[LedgerAccountOut]:
    """Balances only for those who may see the books."""
    sums: dict[UUID, Any] = {}
    if show := ctx.grants.has("accounting:read"):
        sums = {
            a: x
            for a, x in ctx.db.execute(
                select(JournalLine.account_id, func.sum(reports.NET))
                .where(JournalLine.tenant_id == ctx.tenant_id, JournalLine.posted_on <= today(ctx))
                .group_by(JournalLine.account_id)
            )
        }
    out = []
    for a in ctx.db.execute(
        select(Account).where(Account.tenant_id == ctx.tenant_id).order_by(Account.code)
    ).scalars():
        x = LedgerAccountOut.model_validate(a)
        x.balance = sums.get(a.id, reports.ZERO) if show else None
        out.append(x)
    return out


@router.post("/accounts", status_code=201)
def create_account(body: AccountIn, ctx: Manage) -> LedgerAccountOut:
    return LedgerAccountOut.model_validate(service.create_account(ctx, body))


@router.patch("/accounts/{account_id}")
def update_account(account_id: UUID, body: AccountPatch, ctx: Manage) -> LedgerAccountOut:
    return LedgerAccountOut.model_validate(service.update_account(ctx, account_id, body))


@router.get("/accounts/{account_id}/ledger")
def get_ledger(account_id: UUID, ctx: Read, from_day: Day = None, to_day: Day = None) -> LedgerOut:
    return reports.ledger(ctx, account_id, *reports.period(ctx, from_day, to_day))


# --- Months ---------------------------------------------------------------------------------------------


@router.get("/fiscal-periods")
def list_months(ctx: Read) -> list[MonthOut]:
    """From the first entry to this month, the latest first."""
    reports.books(ctx)
    known = {
        p.month: (p, name)
        for p, name in ctx.db.execute(
            select(FiscalPeriod, User.full_name)
            .join(User, User.id == FiscalPeriod.changed_by)
            .where(FiscalPeriod.tenant_id == ctx.tenant_id)
        )
    }
    may, now_ = ctx.grants.has("period:close"), today(ctx).replace(day=1)
    next_, first_open = service.to_close(ctx), posting.open_from(ctx)
    out: list[MonthOut] = []
    month = service.first_month(ctx)
    if known:
        month = min(month, *known)
    while month <= now_ and len(out) < 240:
        p, name = known.get(month, (None, None))
        closed = p is not None and p.status == "closed"
        out.append(
            MonthOut(
                month=month, status="closed" if closed else "open", changed_by_name=name,
                changed_at=p.changed_at if p else None, reason=p.reason if p else None,
                can_close=may and month == next_ and month < now_,
                can_reopen=may and closed and service.next_month(month) == first_open,
            )
        )  # fmt: skip
        month = service.next_month(month)
    return out[::-1]


@router.post("/fiscal-periods/{month}/close", status_code=204)
def close_month(month: date, ctx: Close) -> None:
    service.close_month(ctx, month)


@router.post("/fiscal-periods/{month}/reopen", status_code=204)
def reopen_month(month: date, body: ReasonIn, ctx: Close) -> None:
    service.reopen_month(ctx, month, body.reason)


# --- Journal --------------------------------------------------------------------------------------------

Author, Approver = aliased(User), aliased(User)


def _entry(ctx: TenantContext, row: Any) -> EntryOut:
    e, author, approver = row
    lines = ctx.db.execute(
        select(JournalLine, Account)
        .join(Account, (Account.tenant_id == JournalLine.tenant_id) & (Account.id == JournalLine.account_id))
        .where(JournalLine.tenant_id == ctx.tenant_id, JournalLine.entry_id == e.id)
        .order_by(JournalLine.credit, Account.code, JournalLine.id)
    )
    return EntryOut(
        id=e.id, number=e.number, posted_on=e.posted_on, source_date=e.source_date, source_kind=e.source_kind,
        source_id=e.source_id, source_number=e.source_number, description=e.description, created_by_name=author,
        approved_by_name=approver, created_at=e.created_at,
        lines=[
            EntryLineOut(account_id=a.id, code=a.code, account=a.name, debit=x.debit, credit=x.credit)
            for x, a in lines
        ],
    )  # fmt: skip


@router.get("/journal-entries")
def list_entries(
    ctx: Read,
    page: Paging,
    q: Annotated[str | None, Query(max_length=60)] = None,
    source_id: UUID | None = None,
) -> Page[EntryOut]:
    stmt = (
        select(JournalEntry, Author.full_name, Approver.full_name)
        .outerjoin(Author, Author.id == JournalEntry.created_by)
        .outerjoin(Approver, Approver.id == JournalEntry.approved_by)
        .where(JournalEntry.tenant_id == ctx.tenant_id)
    )
    if source_id:
        stmt = stmt.where(JournalEntry.source_id == source_id)
    if q:
        stmt = stmt.where(
            JournalEntry.source_number.icontains(q, autoescape=True)
            | JournalEntry.description.icontains(q, autoescape=True)
        )
    return paginate(ctx.db, stmt, JournalEntry, page, lambda r: _entry(ctx, r))


@router.post("/journal-entries/{entry_id}/reverse", status_code=201)
def reverse_entry(entry_id: UUID, body: ReverseIn, ctx: Propose) -> JournalOut:
    """Proposes the opposite of an entry by hand. Somebody else approves it."""
    return _journal_out(ctx, service.reverse_entry(ctx, entry_id, body.entry_on, body.reason))


def _journals(ctx: TenantContext) -> Any:
    return (
        select(ManualJournal, Author.full_name, Approver.full_name)
        .join(Author, Author.id == ManualJournal.created_by)
        .outerjoin(Approver, Approver.id == ManualJournal.decided_by)
        .where(ManualJournal.tenant_id == ctx.tenant_id)
    )


def _journal(ctx: TenantContext, row: Any) -> JournalOut:
    j, author, decider = row
    known = {
        a.id: a
        for a in ctx.db.execute(
            select(Account).where(
                Account.tenant_id == ctx.tenant_id, Account.id.in_({UUID(x["account_id"]) for x in j.lines})
            )
        ).scalars()
    }
    lines = []
    for x in j.lines:
        a, amount = known[UUID(x["account_id"])], Decimal(x["amount"])
        lines.append(
            EntryLineOut(
                account_id=a.id, code=a.code, account=a.name, debit=max(amount, reports.ZERO),
                credit=max(-amount, reports.ZERO),
            )
        )  # fmt: skip
    return JournalOut(
        id=j.id, number=j.number, entry_on=j.entry_on, description=j.description, status=j.status,
        created_by_name=author, created_at=j.created_at, decided_by_name=decider, decision_note=j.decision_note,
        can_decide=j.status == "submitted" and ctx.grants.has("journal:approve") and j.created_by != ctx.user_id,
        lines=lines,
    )  # fmt: skip


def _journal_out(ctx: TenantContext, journal_id: UUID) -> JournalOut:
    stmt = _journals(ctx).where(ManualJournal.id == journal_id).execution_options(populate_existing=True)
    return _journal(ctx, ctx.db.execute(stmt).one())


@router.get("/journals")
def list_journals(
    ctx: Annotated[TenantContext, require("accounting:read", "journal:create", "journal:approve")],
    page: Paging,
) -> Page[JournalOut]:
    return paginate(ctx.db, _journals(ctx), ManualJournal, page, lambda r: _journal(ctx, r))


@router.post("/journals", status_code=201)
def propose_journal(
    body: JournalIn, response: Response, ctx: Propose, key: RequiredIdempotencyKey
) -> JournalOut:
    return _once(
        ctx,
        response,
        key,
        "POST /journals",
        body,
        JournalOut,
        lambda: _journal_out(ctx, service.propose(ctx, body)),
    )


@router.post("/journals/{journal_id}/approve")
def approve_journal(journal_id: UUID, body: DecisionIn, ctx: DecideJournal) -> JournalOut:
    service.decide_journal(ctx, journal_id, approve=True, note=body.note)
    return _journal_out(ctx, journal_id)


@router.post("/journals/{journal_id}/reject")
def reject_journal(journal_id: UUID, body: DecisionIn, ctx: DecideJournal) -> JournalOut:
    service.decide_journal(ctx, journal_id, approve=False, note=body.note)
    return _journal_out(ctx, journal_id)


# --- Expenses -------------------------------------------------------------------------------------------


def _expenses(ctx: TenantContext) -> Any:
    stmt = (
        select(Expense, Account.name, Branch.name, Author.full_name, Approver.full_name)
        .join(Account, (Account.tenant_id == Expense.tenant_id) & (Account.id == Expense.account_id))
        .outerjoin(Branch, (Branch.tenant_id == Expense.tenant_id) & (Branch.id == Expense.branch_id))
        .join(Author, Author.id == Expense.created_by)
        .outerjoin(Approver, Approver.id == Expense.decided_by)
        .where(Expense.tenant_id == ctx.tenant_id)
    )
    if ctx.grants.has("accounting:read") or ctx.grants.has("expense:approve"):
        return stmt
    return stmt.where(Expense.created_by == ctx.user_id)


def _expense(ctx: TenantContext, row: Any) -> ExpenseOut:
    e, account, branch, author, decider = row
    return ExpenseOut(
        id=e.id, number=e.number, branch_id=e.branch_id, branch_name=branch, account_id=e.account_id, account=account,
        payee=e.payee, description=e.description, reference=e.reference, expense_on=e.expense_on, due_on=e.due_on,
        net=e.net, tax=e.tax, total=e.net + e.tax,
        open=e.net + e.tax - e.paid if e.status == "approved" else reports.ZERO, status=e.status,
        created_by_name=author, created_at=e.created_at, decided_by_name=decider, decision_note=e.decision_note,
        can_decide=e.status == "submitted" and ctx.grants.has("expense:approve") and e.created_by != ctx.user_id,
    )  # fmt: skip


def _expense_out(ctx: TenantContext, expense_id: UUID) -> ExpenseOut:
    stmt = _expenses(ctx).where(Expense.id == expense_id).execution_options(populate_existing=True)
    row = ctx.db.execute(stmt).one_or_none()
    if row is None:
        raise NotFound("Expense not found", code="expense_not_found")
    return _expense(ctx, row)


@router.get("/expenses")
def list_expenses(
    ctx: SeeExpenses,
    page: Paging,
    status: Annotated[str | None, Query(pattern="^(submitted|approved|rejected|voided)$")] = None,
) -> Page[ExpenseOut]:
    stmt = _expenses(ctx)
    if status:
        stmt = stmt.where(Expense.status == status)
    return paginate(ctx.db, stmt, Expense, page, lambda r: _expense(ctx, r))


@router.post("/expenses", status_code=201)
def create_expense(
    body: ExpenseIn, response: Response, ctx: Spend, key: RequiredIdempotencyKey
) -> ExpenseOut:
    return _once(
        ctx, response, key, "POST /expenses", body, ExpenseOut,
        lambda: _expense_out(ctx, service.create_expense(ctx, body)),
    )  # fmt: skip


@router.post("/expenses/{expense_id}/approve")
def approve_expense(expense_id: UUID, body: DecisionIn, ctx: DecideExpense) -> ExpenseOut:
    service.decide_expense(ctx, expense_id, approve=True, note=body.note)
    return _expense_out(ctx, expense_id)


@router.post("/expenses/{expense_id}/reject")
def reject_expense(expense_id: UUID, body: DecisionIn, ctx: DecideExpense) -> ExpenseOut:
    service.decide_expense(ctx, expense_id, approve=False, note=body.note)
    return _expense_out(ctx, expense_id)


@router.post("/expenses/{expense_id}/void")
def void_expense(expense_id: UUID, body: ReasonIn, ctx: DecideExpense) -> ExpenseOut:
    service.void_expense(ctx, expense_id, body.reason)
    return _expense_out(ctx, expense_id)


# --- Money out ------------------------------------------------------------------------------------------


@router.get("/payables")
def list_payables(
    ctx: Annotated[TenantContext, require("accounting:read", "payment:record")],
) -> list[PayableOut]:
    """Orders, costs of shipments and expenses that are open, the oldest first. Up to 1,000."""
    return reports.payables(ctx)


def _disbursements(ctx: TenantContext) -> Any:
    return (
        select(Disbursement, Expense, CostComponent, Shipment.number, Account.name, Author.full_name)
        .outerjoin(
            Expense, (Expense.tenant_id == Disbursement.tenant_id) & (Expense.id == Disbursement.expense_id)
        )
        .outerjoin(
            CostComponent,
            (CostComponent.tenant_id == Disbursement.tenant_id) & (CostComponent.id == Disbursement.cost_id),
        )
        .outerjoin(
            Shipment,
            (Shipment.tenant_id == CostComponent.tenant_id) & (Shipment.id == CostComponent.shipment_id),
        )
        .join(
            Account,
            (Account.tenant_id == Disbursement.tenant_id) & (Account.id == Disbursement.money_account_id),
        )
        .join(Author, Author.id == Disbursement.created_by)
        .where(Disbursement.tenant_id == ctx.tenant_id)
    )


def _disbursement(ctx: TenantContext, row: Any) -> DisbursementOut:
    d, e, c, shipment, account, author = row
    return DisbursementOut(
        id=d.id, number=d.number, paid_for=f"{e.number}, {e.payee}" if e else f"{shipment}, {c.description}",
        expense_id=d.expense_id, shipment_id=c.shipment_id if c else None, amount=d.amount,
        currency=c.currency if c else ctx.tenant.base_currency, base_amount=d.base_amount, money_account=account,
        paid_on=d.paid_on, reference=d.reference, created_by_name=author, created_at=d.created_at,
        reversed_at=d.reversed_at, reversal_reason=d.reversal_reason,
    )  # fmt: skip


def _disbursement_out(ctx: TenantContext, disbursement_id: UUID) -> DisbursementOut:
    stmt = _disbursements(ctx).where(Disbursement.id == disbursement_id)
    return _disbursement(ctx, ctx.db.execute(stmt.execution_options(populate_existing=True)).one())


@router.get("/disbursements")
def list_disbursements(
    ctx: Annotated[TenantContext, require("accounting:read", "payment:record")], page: Paging
) -> Page[DisbursementOut]:
    return paginate(ctx.db, _disbursements(ctx), Disbursement, page, lambda r: _disbursement(ctx, r))


@router.post("/disbursements", status_code=201)
def record_disbursement(
    body: DisbursementIn, response: Response, ctx: Pay, key: RequiredIdempotencyKey
) -> DisbursementOut:
    """Records money that was paid for an expense or a cost of a shipment. Moves none."""
    return _once(
        ctx, response, key, "POST /disbursements", body, DisbursementOut,
        lambda: _disbursement_out(ctx, service.pay(ctx, body)),
    )  # fmt: skip


@router.post("/disbursements/{disbursement_id}/reverse")
def reverse_disbursement(disbursement_id: UUID, body: ReasonIn, ctx: Pay) -> DisbursementOut:
    service.reverse_disbursement(ctx, disbursement_id, body.reason)
    return _disbursement_out(ctx, disbursement_id)


def _refunds(ctx: TenantContext) -> Any:
    return (
        select(CustomerRefund, CustomerPayment.number, Customer.name, Account.name, Author.full_name)
        .join(
            CustomerPayment,
            (CustomerPayment.tenant_id == CustomerRefund.tenant_id)
            & (CustomerPayment.id == CustomerRefund.payment_id),
        )
        .join(
            Customer,
            (Customer.tenant_id == CustomerRefund.tenant_id) & (Customer.id == CustomerRefund.customer_id),
        )
        .join(
            Account,
            (Account.tenant_id == CustomerRefund.tenant_id) & (Account.id == CustomerRefund.money_account_id),
        )
        .join(Author, Author.id == CustomerRefund.created_by)
        .where(CustomerRefund.tenant_id == ctx.tenant_id, customers.visible(ctx))
    )


def _refund(ctx: TenantContext, row: Any) -> RefundOut:
    r, payment, customer, account, author = row
    return RefundOut(
        id=r.id, number=r.number, payment_id=r.payment_id, payment_number=payment, customer_id=r.customer_id,
        customer_name=customer, amount=r.amount, money_account=account, paid_on=r.paid_on, reference=r.reference,
        reason=r.reason, status=r.status, created_by_name=author, created_at=r.created_at,
        decision_note=r.decision_note,
        can_decide=r.status == "submitted" and ctx.grants.has("expense:approve") and r.created_by != ctx.user_id,
    )  # fmt: skip


def _refund_out(ctx: TenantContext, refund_id: UUID) -> RefundOut:
    stmt = _refunds(ctx).where(CustomerRefund.id == refund_id).execution_options(populate_existing=True)
    return _refund(ctx, ctx.db.execute(stmt).one())


@router.get("/customer-refunds")
def list_refunds(ctx: SeeRefunds, page: Paging) -> Page[RefundOut]:
    return paginate(ctx.db, _refunds(ctx), CustomerRefund, page, lambda r: _refund(ctx, r))


@router.post("/customer-refunds", status_code=201)
def request_refund(body: RefundIn, response: Response, ctx: Cash, key: RequiredIdempotencyKey) -> RefundOut:
    """Money given back to a customer. Counts once somebody else approved it."""
    return _once(
        ctx, response, key, "POST /customer-refunds", body, RefundOut,
        lambda: _refund_out(ctx, service.request_refund(ctx, body)),
    )  # fmt: skip


@router.post("/customer-refunds/{refund_id}/approve")
def approve_refund(refund_id: UUID, body: DecisionIn, ctx: DecideExpense) -> RefundOut:
    service.decide_refund(ctx, refund_id, approve=True, note=body.note)
    return _refund_out(ctx, refund_id)


@router.post("/customer-refunds/{refund_id}/reject")
def reject_refund(refund_id: UUID, body: DecisionIn, ctx: DecideExpense) -> RefundOut:
    service.decide_refund(ctx, refund_id, approve=False, note=body.note)
    return _refund_out(ctx, refund_id)


# --- Bank -----------------------------------------------------------------------------------------------


@router.post("/bank-statements")
def import_statement(body: StatementIn, ctx: Bank) -> ImportOut:
    """Safe to repeat: lines that are known are left out. Never changes the books."""
    return bank.import_statement(ctx, body)


@router.get("/bank-lines")
def list_bank_lines(account_id: UUID, ctx: Bank, open_only: bool = True) -> list[BankLineOut]:
    return bank.bank_lines(ctx, account_id, open_only=open_only)


@router.get("/bank-position")
def get_bank_position(account_id: UUID, ctx: Bank, day: Day = None) -> BankPosition:
    return bank.position(ctx, account_id, day or today(ctx))


@router.post("/bank-lines/{line_id}/match", status_code=204)
def match_bank_line(line_id: UUID, body: MatchIn, ctx: Bank) -> None:
    bank.match(ctx, line_id, body.journal_line_ids)


@router.post("/bank-lines/{line_id}/unmatch", status_code=204)
def unmatch_bank_line(line_id: UUID, ctx: Bank) -> None:
    bank.unmatch(ctx, line_id)


# --- Reports --------------------------------------------------------------------------------------------


@router.get("/reports/profit-and-loss")
def profit_and_loss(
    ctx: Read, from_day: Day = None, to_day: Day = None, branch_id: UUID | None = None
) -> ProfitOut:
    return reports.profit(ctx, *reports.period(ctx, from_day, to_day), branch_id)


@router.get("/reports/balance-sheet")
def get_balance_sheet(ctx: Read, day: Day = None) -> BalanceSheetOut:
    return reports.balance_sheet(ctx, day or today(ctx))


@router.get("/reports/trial-balance")
def get_trial_balance(ctx: Read, from_day: Day = None, to_day: Day = None) -> TrialOut:
    return reports.trial_balance(ctx, *reports.period(ctx, from_day, to_day))


@router.get("/reports/cash-flow")
def get_cash_flow(ctx: Read, from_day: Day = None, to_day: Day = None) -> CashFlowOut:
    return reports.cash_flow(ctx, *reports.period(ctx, from_day, to_day))


@router.get("/reports/tax")
def get_tax(ctx: Read, from_day: Day = None, to_day: Day = None) -> TaxOut:
    return reports.tax(ctx, *reports.period(ctx, from_day, to_day))


@router.get("/reports/controls")
def get_controls(ctx: Read) -> ControlsOut:
    """Whether the books agree with stock, invoices, payments and orders."""
    return reports.controls(ctx)


@router.get(
    "/reports/journal/export",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}},
)
def export_journal(
    ctx: Annotated[TenantContext, require("report:export")], from_day: Day = None, to_day: Day = None
) -> Response:
    start, end = reports.period(ctx, from_day, to_day)
    text = reports.journal_csv(ctx, start, end)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "journal.exported", target=("tenant", ctx.tenant_id),
        changes={"from": start.isoformat(), "to": end.isoformat()},
    )  # fmt: skip
    headers = {
        "Content-Disposition": f'attachment; filename="journal-{start}-{end}.csv"',
        "Cache-Control": "no-store",
    }
    return Response(text, media_type="text/csv; charset=utf-8", headers=headers)
