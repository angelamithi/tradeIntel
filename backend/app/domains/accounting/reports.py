"""Reports from the journal. Every figure is a sum of posted lines, so all reports agree with each other.

Amounts are shown the way people read them: income, liabilities and equity as positive numbers.
"""

import csv
import io
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Row, case, exists, func, or_, select, union_all

from app.core.errors import Conflict, Unprocessable
from app.domains.accounting.lookup import get_account
from app.domains.accounting.models import (
    Account,
    AccountingSettings,
    Disbursement,
    Expense,
    JournalEntry,
    JournalLine,
)
from app.domains.accounting.schemas import (
    BalanceSheetOut,
    CashFlowOut,
    CashGroup,
    ControlRow,
    ControlsOut,
    LedgerAccountOut,
    LedgerLine,
    LedgerOut,
    PayableOut,
    ProfitOut,
    ReportLine,
    TaxOut,
    TaxRow,
    TrialOut,
    TrialRow,
)
from app.domains.audit.service import csv_safe
from app.domains.catalogue import service as catalogue
from app.domains.imports.models import CostComponent, Shipment
from app.domains.inventory.models import StockItem
from app.domains.purchasing.models import (
    PurchaseOrder,
    PurchaseOrderItem,
    Receipt,
    ReceiptItem,
    SupplierPayment,
)
from app.domains.sales.models import (
    CreditNote,
    CreditNoteItem,
    CustomerPayment,
    Delivery,
    DeliveryItem,
    Invoice,
    InvoiceItem,
    SalesReturnItem,
)
from app.domains.sourcing.models import Supplier
from app.domains.sourcing.service import today
from app.security.authz import TenantContext

ZERO = Decimal(0)
MAX_LINES = 1000
MAX_EXPORT = 200_000
NET = JournalLine.debit - JournalLine.credit


def books(ctx: TenantContext) -> AccountingSettings:
    row = ctx.db.get(AccountingSettings, ctx.tenant_id, populate_existing=True)
    if row is None:
        raise Conflict("The books were not started yet", code="accounting_not_started")
    return row


def period(ctx: TenantContext, from_day: date | None, to_day: date | None) -> tuple[date, date]:
    """Without dates: this month so far."""
    end = to_day or today(ctx)
    start = from_day or end.replace(day=1)
    if not start <= end or (end - start).days > 366 * 5:
        raise Unprocessable("Choose a period of up to five years", code="invalid_period")
    return start, end


def _sums(ctx: TenantContext, *conditions: Any) -> list[Row[Any]]:
    """(account, debit less credit), by number of the account. Accounts without any are left out."""
    return list(
        ctx.db.execute(
            select(Account, func.sum(NET))
            .join(
                JournalLine,
                (JournalLine.tenant_id == Account.tenant_id) & (JournalLine.account_id == Account.id),
            )
            .where(Account.tenant_id == ctx.tenant_id, *conditions)
            .group_by(Account.id)
            .order_by(Account.code)
        ).all()
    )


def _line(a: Account, amount: Decimal, before: Decimal | None = None) -> ReportLine:
    return ReportLine(account_id=a.id, code=a.code, account=a.name, amount=amount, before=before)


# --- Profit and loss ------------------------------------------------------------------------------------

RESULT = ("income", "cost_of_sales", "expense", "other")


def profit(
    ctx: TenantContext, from_day: date, to_day: date, branch_id: UUID | None = None, *, compare: bool = True
) -> ProfitOut:
    row = books(ctx)
    branch = [JournalLine.branch_id == branch_id] if branch_id else []

    def of(start: date, end: date) -> dict[str, dict[UUID, tuple[Account, Decimal]]]:
        found: dict[str, dict[UUID, tuple[Account, Decimal]]] = {t: {} for t in RESULT}
        for a, amount in _sums(
            ctx, Account.type.in_(RESULT), JournalLine.posted_on.between(start, end), *branch
        ):
            # Costs positive in their own part, income and other results positive if they add to the result
            found[a.type][a.id] = (a, amount if a.type in ("cost_of_sales", "expense") else -amount)
        return found

    def totals(x: dict[str, dict[UUID, tuple[Account, Decimal]]]) -> dict[str, Decimal]:
        s = {t: sum((amount for _, amount in x[t].values()), ZERO) for t in RESULT}
        gross = s["income"] - s["cost_of_sales"]
        return {
            "net_sales": s["income"], "cost_of_goods": s["cost_of_sales"], "gross_profit": gross,
            "operating_expenses": s["expense"], "operating_profit": gross - s["expense"],
            "other_result": s["other"], "result": gross - s["expense"] + s["other"],
        }  # fmt: skip

    now_ = of(from_day, to_day)
    length = to_day - from_day + timedelta(days=1)
    whole = from_day.day == 1 and (to_day + timedelta(days=1)).day == 1
    # Whole months are compared with as many whole months before
    start = from_day - length
    if whole:
        months = (to_day.year - from_day.year) * 12 + to_day.month - from_day.month + 1
        index = from_day.year * 12 + from_day.month - 1 - months
        start = date(index // 12, index % 12 + 1, 1)
    past = of(start, from_day - timedelta(days=1)) if compare else None

    def lines(kind: str) -> list[ReportLine]:
        old = past[kind] if past else {}
        every = {**old, **now_[kind]}
        return [
            _line(a, now_[kind].get(i, (a, ZERO))[1], old.get(i, (a, ZERO))[1] if past else None)
            for i, (a, _) in sorted(every.items(), key=lambda x: x[1][0].code)
        ]

    t = totals(now_)
    return ProfitOut(
        currency=ctx.tenant.base_currency,
        from_day=from_day,
        to_day=to_day,
        posted_until=row.posted_until,
        income=lines("income"),
        cost_of_sales=lines("cost_of_sales"),
        expenses=lines("expense"),
        other=lines("other"),
        before=totals(past) if past else None,
        gross_margin_percent=round(t["gross_profit"] / t["net_sales"] * 100, 1)
        if t["net_sales"] > 0
        else None,
        **t,
    )


# --- Balance sheet --------------------------------------------------------------------------------------


def year_start(ctx: TenantContext, day: date) -> date:
    month = books(ctx).year_starts_in
    return date(day.year if day.month >= month else day.year - 1, month, 1)


def _advances(ctx: TenantContext, day: date, parts: dict[str, list[ReportLine]]) -> None:
    """Orders that were paid before the goods came are something we own, not a smaller debt to other
    suppliers."""
    of_order = (
        select(func.sum(NET).label("open"))
        .join(Account, (Account.tenant_id == JournalLine.tenant_id) & (Account.id == JournalLine.account_id))
        .where(
            JournalLine.tenant_id == ctx.tenant_id,
            Account.role == "supplier_payable",
            JournalLine.posted_on <= day,
        )
        .group_by(JournalLine.order_id)
        .subquery()
    )
    paid: Decimal = ctx.db.execute(
        select(func.coalesce(func.sum(of_order.c.open), 0)).where(of_order.c.open > 0)
    ).scalar_one()
    if not paid:
        return
    account = ctx.db.execute(
        select(Account).where(Account.tenant_id == ctx.tenant_id, Account.role == "supplier_payable")
    ).scalar_one()
    parts["liability"] = [x for x in parts["liability"] if x.account_id != account.id] + [
        _line(account, x.amount + paid) for x in parts["liability"] if x.account_id == account.id
    ]
    if all(x.account_id != account.id for x in parts["liability"]):  # They cancel each other out
        parts["liability"].append(_line(account, paid))
    parts["liability"] = sorted((x for x in parts["liability"] if x.amount), key=lambda x: x.code)
    parts["asset"].append(
        ReportLine(
            account_id=account.id, code=account.code, account="Paid in advance to suppliers", amount=paid
        )
    )


def balance_sheet(ctx: TenantContext, day: date) -> BalanceSheetOut:
    row, start = books(ctx), year_start(ctx, day)
    parts: dict[str, list[ReportLine]] = {"asset": [], "liability": [], "equity": []}
    earlier = this = ZERO
    for a, amount in _sums(ctx, JournalLine.posted_on <= day, Account.type.not_in(RESULT)):
        if amount:
            parts[a.type].append(_line(a, amount if a.type == "asset" else -amount))
    _advances(ctx, day, parts)
    for _, amount in _sums(ctx, JournalLine.posted_on < start, Account.type.in_(RESULT)):
        earlier -= amount
    for _, amount in _sums(ctx, JournalLine.posted_on.between(start, day), Account.type.in_(RESULT)):
        this -= amount
    total = {k: sum((x.amount for x in v), ZERO) for k, v in parts.items()}
    return BalanceSheetOut(
        currency=ctx.tenant.base_currency, day=day, posted_until=row.posted_until, assets=parts["asset"],
        liabilities=parts["liability"], equity=parts["equity"], earlier_results=earlier, this_year=this,
        total_assets=total["asset"], total_liabilities=total["liability"],
        total_equity=total["equity"] + earlier + this,
    )  # fmt: skip


def trial_balance(ctx: TenantContext, from_day: date, to_day: date) -> TrialOut:
    row = books(ctx)
    inside = JournalLine.posted_on >= from_day
    found = ctx.db.execute(
        select(
            Account,
            func.coalesce(func.sum(NET).filter(~inside), 0),
            func.coalesce(func.sum(JournalLine.debit).filter(inside), 0),
            func.coalesce(func.sum(JournalLine.credit).filter(inside), 0),
        )
        .join(
            JournalLine, (JournalLine.tenant_id == Account.tenant_id) & (JournalLine.account_id == Account.id)
        )
        .where(Account.tenant_id == ctx.tenant_id, JournalLine.posted_on <= to_day)
        .group_by(Account.id)
        .order_by(Account.code)
    ).all()
    rows = [
        TrialRow(
            account_id=a.id,
            code=a.code,
            account=a.name,
            type=a.type,
            opening=opening,
            debit=debit,
            credit=credit,
            closing=opening + debit - credit,
        )
        for a, opening, debit, credit in found
    ]
    return TrialOut(
        currency=ctx.tenant.base_currency, from_day=from_day, to_day=to_day, posted_until=row.posted_until,
        rows=rows, debit=sum((r.debit for r in rows), ZERO), credit=sum((r.credit for r in rows), ZERO),
    )  # fmt: skip


def ledger(ctx: TenantContext, account_id: UUID, from_day: date, to_day: date) -> LedgerOut:
    """All lines of one account, oldest first. At most 1,000."""
    account = get_account(ctx, account_id)
    of = (JournalLine.tenant_id == ctx.tenant_id, JournalLine.account_id == account.id)
    opening = ctx.db.execute(
        select(func.coalesce(func.sum(NET), 0)).where(*of, JournalLine.posted_on < from_day)
    ).scalar_one()
    rows = ctx.db.execute(
        select(JournalEntry, func.sum(NET))
        .join(
            JournalLine,
            (JournalLine.tenant_id == JournalEntry.tenant_id) & (JournalLine.entry_id == JournalEntry.id),
        )
        .where(*of, JournalLine.posted_on.between(from_day, to_day))
        .group_by(JournalEntry.id)
        .order_by(JournalEntry.posted_on, JournalEntry.number)
        .limit(MAX_LINES + 1)
    ).all()
    if len(rows) > MAX_LINES:
        raise Unprocessable("This period has too many lines. Choose a shorter one", code="period_too_long")
    balance, lines = opening, []
    for e, amount in rows:
        balance += amount
        lines.append(
            LedgerLine(
                entry_id=e.id, number=e.number, posted_on=e.posted_on, source_kind=e.source_kind,
                source_number=e.source_number, description=e.description, amount=amount, balance=balance,
            )
        )  # fmt: skip
    return LedgerOut(
        account=LedgerAccountOut.model_validate(account), from_day=from_day, to_day=to_day, opening=opening,
        closing=balance, lines=lines,
    )  # fmt: skip


# --- Cash -----------------------------------------------------------------------------------------------


def money_balances(ctx: TenantContext, day: date) -> list[ReportLine]:
    books(ctx)
    return [_line(a, amount) for a, amount in _sums(ctx, Account.is_money, JournalLine.posted_on <= day)]


def cash_flow(ctx: TenantContext, from_day: date, to_day: date) -> CashFlowOut:
    """Money that came in and went out, by what it was for. The other side of each entry that touches
    money."""
    row = books(ctx)
    other, mine = JournalLine.__table__.alias("other"), Account.__table__.alias("mine")
    touches = exists().where(
        other.c.tenant_id == JournalLine.tenant_id, other.c.entry_id == JournalLine.entry_id,
        mine.c.tenant_id == other.c.tenant_id, mine.c.id == other.c.account_id, mine.c.is_money,
    )  # fmt: skip
    groups: dict[str, list[ReportLine]] = {"operating": [], "investing": [], "financing": []}
    for a, amount in _sums(ctx, ~Account.is_money, JournalLine.posted_on.between(from_day, to_day), touches):
        if not amount:
            continue
        kind = "operating"
        if a.type == "equity" or (a.type == "liability" and a.role is None):
            kind = "financing"
        elif a.type == "asset" and a.role is None:
            kind = "investing"
        groups[kind].append(_line(a, -amount))
    opening = sum((x.amount for x in money_balances(ctx, from_day - timedelta(days=1))), ZERO)
    out = [CashGroup(name=k, lines=v, total=sum((x.amount for x in v), ZERO)) for k, v in groups.items()]
    change = sum((g.total for g in out), ZERO)
    return CashFlowOut(
        currency=ctx.tenant.base_currency, from_day=from_day, to_day=to_day, posted_until=row.posted_until,
        opening=opening, groups=out, change=change, closing=opening + change,
    )  # fmt: skip


# --- Tax ------------------------------------------------------------------------------------------------


def tax(ctx: TenantContext, from_day: date, to_day: date) -> TaxOut:
    """What was charged and what can be claimed, for the return that a person fills in. Files nothing."""
    row, t = books(ctx), ctx.tenant_id
    sold = (
        select(
            InvoiceItem.tax_code.label("code"),
            InvoiceItem.tax_percent.label("percent"),
            InvoiceItem.net.label("net"),
            InvoiceItem.tax.label("tax"),
        )
        .join(Invoice, (Invoice.tenant_id == InvoiceItem.tenant_id) & (Invoice.id == InvoiceItem.invoice_id))
        .where(InvoiceItem.tenant_id == t, Invoice.issued_on.between(from_day, to_day))
    )
    credited = (
        select(InvoiceItem.tax_code, InvoiceItem.tax_percent, -CreditNoteItem.net, -CreditNoteItem.tax)
        .join(
            CreditNote,
            (CreditNote.tenant_id == CreditNoteItem.tenant_id)
            & (CreditNote.id == CreditNoteItem.credit_note_id),
        )
        .join(
            InvoiceItem,
            (InvoiceItem.tenant_id == CreditNoteItem.tenant_id)
            & (InvoiceItem.id == CreditNoteItem.invoice_item_id),
        )
        .where(
            CreditNoteItem.tenant_id == t,
            CreditNote.status == "issued",
            CreditNote.issued_on.between(from_day, to_day),
        )
    )
    every = union_all(sold, credited).subquery()
    code = func.coalesce(every.c.code, "none")
    sales = [
        TaxRow(code=c, percent=p, net=n, tax=x)
        for c, p, n, x in ctx.db.execute(
            select(code, every.c.percent, func.sum(every.c.net), func.sum(every.c.tax))
            .group_by(code, every.c.percent)
            .order_by(code, every.c.percent)
        )
    ]
    claim = ctx.db.execute(
        select(func.coalesce(func.sum(NET), 0))
        .join(Account, (Account.tenant_id == JournalLine.tenant_id) & (Account.id == JournalLine.account_id))
        .where(
            JournalLine.tenant_id == t,
            Account.role == "input_tax",
            JournalLine.posted_on.between(from_day, to_day),
        )
    ).scalar_one()
    missing = sum(
        ctx.db.execute(
            select(func.count())
            .select_from(m)
            .where(m.tenant_id == t, m.issued_on.between(from_day, to_day), m.fiscal_reference.is_(None))
        ).scalar_one()
        for m in (Invoice, CreditNote)
    )
    collected = sum((s.tax for s in sales), ZERO)
    return TaxOut(
        currency=ctx.tenant.base_currency, from_day=from_day, to_day=to_day, posted_until=row.posted_until,
        sales=sales, collected=collected, to_claim=claim, difference=collected - claim,
        documents_without_reference=missing,
    )  # fmt: skip


# --- What we owe ----------------------------------------------------------------------------------------


def _orders(ctx: TenantContext) -> list[tuple[PurchaseOrder, str, Decimal, Decimal, date | None]]:
    """(order, supplier, owed for accepted goods, paid, first receipt), in the currency of the order."""
    t = ctx.tenant_id
    gross = (
        select(
            PurchaseOrderItem.order_id,
            func.sum(PurchaseOrderItem.quantity * PurchaseOrderItem.unit_price).label("g"),
        )
        .where(PurchaseOrderItem.tenant_id == t)
        .group_by(PurchaseOrderItem.order_id)
        .subquery()
    )
    factor = case((gross.c.g == 0, 1), else_=(gross.c.g - PurchaseOrder.discount) / func.nullif(gross.c.g, 0))
    units = (ReceiptItem.received - ReceiptItem.rejected) / PurchaseOrderItem.units_per_pack
    owed = (
        select(
            Receipt.order_id,
            func.min(Receipt.received_on).label("day"),
            func.sum(func.round(units * PurchaseOrderItem.unit_price * factor, 2)).label("owed"),
        )
        .join(
            ReceiptItem, (ReceiptItem.tenant_id == Receipt.tenant_id) & (ReceiptItem.receipt_id == Receipt.id)
        )
        .join(
            PurchaseOrderItem,
            (PurchaseOrderItem.tenant_id == ReceiptItem.tenant_id)
            & (PurchaseOrderItem.id == ReceiptItem.order_item_id),
        )
        .join(
            PurchaseOrder,
            (PurchaseOrder.tenant_id == Receipt.tenant_id) & (PurchaseOrder.id == Receipt.order_id),
        )
        .join(gross, gross.c.order_id == Receipt.order_id)
        .where(Receipt.tenant_id == t, Receipt.voided_at.is_(None))
        .group_by(Receipt.order_id)
        .subquery()
    )
    paid = (
        select(SupplierPayment.order_id, func.sum(func.round(SupplierPayment.amount, 2)).label("paid"))
        .where(SupplierPayment.tenant_id == t)
        .group_by(SupplierPayment.order_id)
        .subquery()
    )
    a, b = func.coalesce(owed.c.owed, 0), func.coalesce(paid.c.paid, 0)
    rows = ctx.db.execute(
        select(PurchaseOrder, Supplier.name, a, b, owed.c.day)
        .join(
            Supplier,
            (Supplier.tenant_id == PurchaseOrder.tenant_id) & (Supplier.id == PurchaseOrder.supplier_id),
        )
        .outerjoin(owed, owed.c.order_id == PurchaseOrder.id)
        .outerjoin(paid, paid.c.order_id == PurchaseOrder.id)
        .where(PurchaseOrder.tenant_id == t, or_(a != 0, b != 0))
        .order_by(owed.c.day.nulls_last(), PurchaseOrder.number)
    )
    return [tuple(r) for r in rows]


def _costs(ctx: TenantContext) -> list[Row[Any]]:
    paid = (
        select(
            Disbursement.cost_id,
            func.sum(Disbursement.amount).label("paid"),
            func.sum(Disbursement.settles).label("s"),
        )
        .where(Disbursement.tenant_id == ctx.tenant_id, Disbursement.reversed_at.is_(None))
        .group_by(Disbursement.cost_id)
        .subquery()
    )
    return list(
        ctx.db.execute(
            select(CostComponent, Shipment.number, func.coalesce(paid.c.paid, 0), func.coalesce(paid.c.s, 0))
            .join(
                Shipment,
                (Shipment.tenant_id == CostComponent.tenant_id) & (Shipment.id == CostComponent.shipment_id),
            )
            .outerjoin(paid, paid.c.cost_id == CostComponent.id)
            .where(
                CostComponent.tenant_id == ctx.tenant_id,
                CostComponent.stage == "actual",
                CostComponent.voided_at.is_(None),
                CostComponent.base_amount > 0,
            )
            .order_by(CostComponent.incurred_on, CostComponent.id)
        ).all()
    )


def payables(ctx: TenantContext) -> list[PayableOut]:
    """What is open now, the oldest first. Orders that were paid in advance have a negative amount."""
    out, day, base = [], today(ctx), ctx.tenant.base_currency
    rates: dict[str, Decimal | None] = {}

    def rate(currency: str) -> Decimal | None:
        if currency not in rates:
            rates[currency] = catalogue.rate_on(ctx.db, ctx.tenant_id, currency, base, day)
        return rates[currency]

    for order, supplier, owed, paid, received in _orders(ctx):
        if owed == paid:
            continue
        r = rate(order.currency)
        out.append(
            PayableOut(
                kind="order", id=order.id, number=order.number, payee=supplier,
                description="Goods accepted" if owed > paid else "Paid before the goods were accepted",
                shipment_id=None, day=received or order.created_at.date(), has_due_date=False,
                currency=order.currency, amount=owed, paid=paid, open=owed - paid,
                base_open=None if r is None else round((owed - paid) * r, 2),
            )
        )  # fmt: skip
    for c, number, paid, settled in _costs(ctx):
        if c.amount == paid:
            continue
        out.append(
            PayableOut(
                kind="cost",
                id=c.id,
                number=c.evidence or number,
                payee=c.description,
                description=f"For {number}",
                shipment_id=c.shipment_id,
                day=c.incurred_on,
                has_due_date=False,
                currency=c.currency,
                amount=c.amount,
                paid=paid,
                open=c.amount - paid,
                base_open=c.base_amount - settled,
            )
        )
    for e in ctx.db.execute(
        select(Expense)
        .where(
            Expense.tenant_id == ctx.tenant_id,
            Expense.status == "approved",
            Expense.paid < Expense.net + Expense.tax,
        )
        .order_by(Expense.due_on, Expense.id)
    ).scalars():
        left = e.net + e.tax - e.paid
        out.append(
            PayableOut(
                kind="expense",
                id=e.id,
                number=e.number,
                payee=e.payee,
                description=e.description,
                shipment_id=None,
                day=e.due_on,
                has_due_date=True,
                currency=base,
                amount=e.net + e.tax,
                paid=e.paid,
                open=left,
                base_open=left,
            )
        )
    return sorted(out, key=lambda p: (p.day, p.number))[:1000]


# --- Do the books agree with the records? ---------------------------------------------------------------


def controls(ctx: TenantContext) -> ControlsOut:
    """Adds up the records again and compares. A difference right after a change only means: not posted
    yet."""
    row, t, db = books(ctx), ctx.tenant_id, ctx.db

    def total(expression: Any, *conditions: Any) -> Any:
        return db.execute(select(func.coalesce(func.sum(expression), 0)).where(*conditions)).scalar_one()

    left = Invoice.total - Invoice.paid - Invoice.credited
    sent = db.execute(
        select(func.coalesce(func.sum(DeliveryItem.cost), 0))
        .join(
            Delivery,
            (Delivery.tenant_id == DeliveryItem.tenant_id) & (Delivery.id == DeliveryItem.delivery_id),
        )
        .where(DeliveryItem.tenant_id == t)
    ).scalar_one()
    records: dict[str, Decimal] = {
        "receivable": total(left, Invoice.tenant_id == t),
        "customer_deposits": -total(
            CustomerPayment.amount - CustomerPayment.allocated - CustomerPayment.refunded,
            CustomerPayment.tenant_id == t,
            CustomerPayment.reversed_at.is_(None),
        ),
        "inventory": total(StockItem.value, StockItem.tenant_id == t),
        "uninvoiced_goods": sent
        - total(InvoiceItem.cost, InvoiceItem.tenant_id == t)
        - total(SalesReturnItem.uninvoiced_cost, SalesReturnItem.tenant_id == t),
        "other_payable": -sum((c.base_amount - settled for c, _, _, settled in _costs(ctx)), ZERO)
        - total(
            Expense.net + Expense.tax - Expense.paid, Expense.tenant_id == t, Expense.status == "approved"
        ),
    }
    accounts = {
        a.role: a
        for a in db.execute(
            select(Account).where(Account.tenant_id == t, Account.role.is_not(None))
        ).scalars()
    }
    sums = {a.role: amount for a, amount in _sums(ctx, Account.role.is_not(None))}
    rows = [
        ControlRow(
            account_id=accounts[role].id,
            account=accounts[role].name,
            books=sums.get(role, ZERO),
            records=value,
            difference=sums.get(role, ZERO) - value,
        )
        for role, value in records.items()
    ]
    # Orders are compared in their own currency: in ours, each amount keeps the rate of its day.
    posted: dict[UUID | None, Decimal] = {
        i: x
        for i, x in db.execute(
            select(JournalLine.order_id, func.sum(JournalLine.foreign_amount))
            .where(JournalLine.tenant_id == t, JournalLine.account_id == accounts["supplier_payable"].id)
            .group_by(JournalLine.order_id)
        )
    }
    wrong = ZERO
    owed = {o.id: paid - amount for o, _, amount, paid, _ in _orders(ctx)}
    for id_ in owed.keys() | posted.keys():
        wrong += abs((posted.get(id_) or ZERO) - (owed.get(id_, ZERO) if id_ else ZERO))
    book = sums.get("supplier_payable", ZERO)
    rows.insert(
        0,
        ControlRow(
            account_id=accounts["supplier_payable"].id,
            account=accounts["supplier_payable"].name,
            books=book,
            records=book - wrong,
            difference=wrong,
        ),
    )
    return ControlsOut(
        posted_until=row.posted_until, balanced=total(NET, JournalLine.tenant_id == t) == 0, rows=rows
    )


# --- Export ---------------------------------------------------------------------------------------------


def to_csv(header: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for r in rows:
        # A negative amount is no formula, and it has to stay a number
        writer.writerow([x if isinstance(x, Decimal | int) else csv_safe(x) for x in r])
    return out.getvalue()


def journal_csv(ctx: TenantContext, from_day: date, to_day: date) -> str:
    """Every line, for the accountant's own software. At most 200,000."""
    books(ctx)
    rows = ctx.db.execute(
        select(JournalEntry, Account.code, Account.name, JournalLine.debit, JournalLine.credit)
        .join(
            JournalLine,
            (JournalLine.tenant_id == JournalEntry.tenant_id) & (JournalLine.entry_id == JournalEntry.id),
        )
        .join(Account, (Account.tenant_id == JournalLine.tenant_id) & (Account.id == JournalLine.account_id))
        .where(JournalEntry.tenant_id == ctx.tenant_id, JournalEntry.posted_on.between(from_day, to_day))
        .order_by(JournalEntry.number, JournalLine.credit, Account.code)
        .limit(MAX_EXPORT + 1)
    ).all()
    if len(rows) > MAX_EXPORT:
        raise Unprocessable("This period has too many lines. Choose a shorter one", code="period_too_long")
    return to_csv(
        [
            "entry",
            "date",
            "date_of_record",
            "record",
            "record_number",
            "description",
            "account",
            "account_name",
            "debit",
            "credit",
        ],
        [
            [
                e.number,
                e.posted_on,
                e.source_date,
                e.source_kind,
                e.source_number,
                e.description,
                code,
                name,
                d,
                c,
            ]
            for e, code, name, d, c in rows
        ],
    )
