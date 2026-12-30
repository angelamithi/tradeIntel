"""Accounts, for modules that record money."""

from uuid import UUID

from sqlalchemy import select

from app.core.errors import NotFound, Unprocessable
from app.domains.accounting.models import Account
from app.security.authz import TenantContext


def get_account(ctx: TenantContext, account_id: UUID, *, lock: bool = False) -> Account:
    stmt = select(Account).where(Account.tenant_id == ctx.tenant_id, Account.id == account_id)
    row = ctx.db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
    if row is None:
        raise NotFound("Account not found", code="account_not_found")
    return row


def money_account(ctx: TenantContext, account_id: UUID) -> Account:
    row = get_account(ctx, account_id)
    if not row.is_money or not row.is_active:
        raise Unprocessable("Choose an account that holds money", code="not_a_money_account")
    return row
