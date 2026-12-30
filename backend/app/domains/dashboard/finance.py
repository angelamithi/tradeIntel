from datetime import timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select

from app.domains.accounting import reports
from app.domains.accounting.models import AccountingSettings, CustomerRefund, Expense, ManualJournal
from app.domains.sourcing.service import today
from app.security.authz import TenantContext

ZERO = Decimal(0)


class MoneyBalance(BaseModel):
    account: str
    balance: Decimal


class FinancePart(BaseModel):
    """From the books. The first four are of the chosen days, the others as of now."""

    net_sales: Decimal
    gross_profit: Decimal
    operating_expenses: Decimal
    operating_profit: Decimal
    money: list[MoneyBalance]
    money_total: Decimal
    payable: Decimal  # Open and not paid in advance, at today's exchange rates
    payable_late: Decimal  # Only expenses have a due date
    payable_without_rate: int
    waiting: int  # Expenses, refunds and journal entries nobody decided about
    not_posted: int


def finance(ctx: TenantContext, days: int) -> FinancePart | None:
    """None before the books were started."""
    settings = ctx.db.get(AccountingSettings, ctx.tenant_id)
    if settings is None:
        return None
    day = today(ctx)
    p = reports.profit(ctx, day - timedelta(days=days), day, compare=False)
    money = [MoneyBalance(account=x.account, balance=x.amount) for x in reports.money_balances(ctx, day)]
    owed = [x for x in reports.payables(ctx) if x.open > 0]

    def undecided(model: Any) -> int:
        stmt = select(func.count()).select_from(model)
        found: int = ctx.db.execute(
            stmt.where(model.tenant_id == ctx.tenant_id, model.status == "submitted")
        ).scalar_one()
        return found

    return FinancePart(
        net_sales=p.net_sales, gross_profit=p.gross_profit, operating_expenses=p.operating_expenses,
        operating_profit=p.operating_profit, money=money, money_total=sum((m.balance for m in money), ZERO),
        payable=sum((x.base_open or ZERO for x in owed), ZERO),
        payable_late=sum((x.base_open or ZERO for x in owed if x.has_due_date and x.day < day), ZERO),
        payable_without_rate=sum(x.base_open is None for x in owed),
        waiting=sum(undecided(m) for m in (Expense, CustomerRefund, ManualJournal)),
        not_posted=len(settings.waiting),
    )  # fmt: skip
