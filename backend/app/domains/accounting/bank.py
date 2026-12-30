"""Statements of the bank and of M-Pesa, compared line by line with the books.

A statement never changes the books. What is only on the statement has to be entered where it belongs,
for example as
an expense for a charge, and is matched afterwards.
"""

import csv
import hashlib
import io
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import Conflict, NotFound, Unprocessable
from app.domains.accounting.lookup import money_account
from app.domains.accounting.models import (
    Account,
    BankLine,
    BankMatch,
    CustomerRefund,
    Disbursement,
    JournalEntry,
    JournalLine,
)
from app.domains.accounting.schemas import (
    BankLineOut,
    BankPosition,
    BookLineOut,
    ImportOut,
    StatementIn,
)
from app.domains.accounting.service import record
from app.domains.purchasing.models import SupplierPayment
from app.domains.sales.models import CustomerPayment
from app.security.authz import TenantContext

ZERO = Decimal(0)
MAX_ROWS = 5000
NEAR = timedelta(days=5)
FORMATS = {"ymd": "%Y-%m-%d", "dmy": "%d-%m-%Y", "mdy": "%m-%d-%Y"}
NET = JournalLine.debit - JournalLine.credit


def _bad(row: int, what: str) -> Unprocessable:
    return Unprocessable(f"Row {row}: {what}", code="invalid_statement", extra={"row": row})


def _number(text: str, row: int) -> Decimal:
    """1,234.50 and (1,234.50) and -1234.5. A comma is a separator of thousands."""
    clean = text.replace(",", "").replace(" ", "")
    if clean.startswith("(") and clean.endswith(")"):
        clean = "-" + clean[1:-1]
    if not clean or clean == "-":
        return ZERO
    try:
        value = Decimal(clean)
    except InvalidOperation:
        raise _bad(row, f"{text[:30]!r} is not an amount") from None
    if not value.is_finite() or abs(value) >= Decimal(10) ** 14 or value != value.quantize(Decimal("0.01")):
        raise _bad(row, f"{text[:30]!r} is not an amount")
    return value


def _day(text: str, order: str, row: int) -> date:
    clean = text.strip().replace("/", "-").replace(".", "-").split(" ")[0].split("T")[0]
    try:
        return datetime.strptime(clean, FORMATS[order]).date()
    except ValueError:
        raise _bad(row, f"{text[:30]!r} is not a date of the chosen form") from None


def parse(body: StatementIn) -> list[dict[str, Any]]:
    rows = list(csv.reader(io.StringIO(body.content), delimiter=body.delimiter))[body.skip_rows :]
    if len(rows) > MAX_ROWS:
        raise Unprocessable(f"At most {MAX_ROWS} lines at once", code="statement_too_long")
    out: list[dict[str, Any]] = []
    seen: Counter[str] = Counter()
    for n, cells in enumerate(rows, body.skip_rows + 1):
        if not any(c.strip() for c in cells):
            continue

        def cell(column: int | None, cells: Sequence[str] = cells, n: int = n) -> str:
            if column is None:
                return ""
            if column >= len(cells):
                raise _bad(n, "a column is missing")
            return cells[column].strip()

        if body.amount_column is not None:
            amount = _number(cell(body.amount_column), n)
        else:
            amount = abs(_number(cell(body.in_column), n)) - abs(_number(cell(body.out_column), n))
        if amount == 0:
            continue
        line = {
            "booked_on": _day(cell(body.date_column), body.date_format, n),
            "amount": amount,
            "reference": cell(body.reference_column)[:100],
            "description": cell(body.description_column)[:300],
            "balance": _number(cell(body.balance_column), n) if cell(body.balance_column) else None,
            "position": n,
        }
        content = "|".join(
            str(line[k]) for k in ("booked_on", "amount", "reference", "description", "balance")
        )
        seen[content] += 1
        line["fingerprint"] = hashlib.sha256(f"{content}|{seen[content]}".encode()).hexdigest()
        out.append(line)
    if not out:
        raise Unprocessable("There are no amounts in this statement", code="statement_empty")
    return out


def import_statement(ctx: TenantContext, body: StatementIn) -> ImportOut:
    account = money_account(ctx, body.account_id)
    lines = parse(body)
    found = (
        ctx.db.execute(
            insert(BankLine)
            .values(
                [
                    {
                        "id": uuid4(),
                        "tenant_id": ctx.tenant_id,
                        "account_id": account.id,
                        "imported_by": ctx.user_id,
                        **x,
                    }
                    for x in lines
                ]
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "account_id", "fingerprint"])
            .returning(BankLine.id)
        )
        .scalars()
        .all()
    )
    matched = _match_references(ctx, account.id, found)
    record(
        ctx,
        "bank.imported",
        "account",
        account.id,
        {"account": account.name, "lines": len(found), "matched": matched},
    )
    return ImportOut(added=len(found), known=len(lines) - len(found), matched=matched)


def _book_lines(ctx: TenantContext, account_id: UUID) -> Any:
    """Lines of the books on this account that no line of a statement explains."""
    return (
        select(JournalLine, JournalEntry)
        .join(
            JournalEntry,
            (JournalEntry.tenant_id == JournalLine.tenant_id) & (JournalEntry.id == JournalLine.entry_id),
        )
        .outerjoin(
            BankMatch,
            (BankMatch.tenant_id == JournalLine.tenant_id) & (BankMatch.journal_line_id == JournalLine.id),
        )
        .where(
            JournalLine.tenant_id == ctx.tenant_id,
            JournalLine.account_id == account_id,
            BankMatch.journal_line_id.is_(None),
        )
        .order_by(JournalLine.posted_on, JournalEntry.number, JournalLine.id)
    )


def _references(ctx: TenantContext, account_id: UUID) -> Any:
    """Entry to the reference of the money, as it stands on the record."""
    out: dict[tuple[str, UUID], str] = {}
    for kind, model in (
        ("customer_payment", CustomerPayment), ("supplier_payment", SupplierPayment),
        ("disbursement", Disbursement), ("customer_refund", CustomerRefund),
    ):  # fmt: skip
        rows = ctx.db.execute(
            select(model.id, model.reference)
            .join(
                JournalEntry,
                (JournalEntry.tenant_id == model.tenant_id)
                & (JournalEntry.source_id == model.id)
                & (JournalEntry.source_kind == kind),
            )
            .join(
                JournalLine,
                (JournalLine.tenant_id == JournalEntry.tenant_id) & (JournalLine.entry_id == JournalEntry.id),
            )
            .where(
                model.tenant_id == ctx.tenant_id, JournalLine.account_id == account_id, model.reference != ""
            )
        )
        out |= {(kind, i): r.upper() for i, r in rows}
    return out


def _match_references(ctx: TenantContext, account_id: UUID, line_ids: Sequence[UUID]) -> int:
    """Only what is certain: the same reference and the same amount, once on each side."""
    if not line_ids:
        return 0
    references = _references(ctx, account_id)
    books: dict[tuple[str, Decimal], list[UUID]] = {}
    for line, entry in ctx.db.execute(_book_lines(ctx, account_id)):
        if reference := references.get((entry.source_kind, entry.source_id)):
            books.setdefault((reference, line.debit - line.credit), []).append(line.id)
    bank: dict[tuple[str, Decimal], list[UUID]] = {}
    for x in ctx.db.execute(
        select(BankLine).where(
            BankLine.tenant_id == ctx.tenant_id, BankLine.id.in_(line_ids), BankLine.reference != ""
        )
    ).scalars():
        bank.setdefault((x.reference.upper(), x.amount), []).append(x.id)
    pairs = [(b[0], books[k][0]) for k, b in bank.items() if len(b) == 1 and len(books.get(k, ())) == 1]
    ctx.db.add_all(
        BankMatch(tenant_id=ctx.tenant_id, journal_line_id=j, bank_line_id=b, matched_by=ctx.user_id)
        for b, j in pairs
    )
    ctx.db.flush()
    return len(pairs)


def _lock_line(ctx: TenantContext, line_id: UUID) -> BankLine:
    """Statements are never changed, so the account is what two people at once wait for."""
    row = ctx.db.execute(
        select(BankLine).where(BankLine.tenant_id == ctx.tenant_id, BankLine.id == line_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Line not found", code="bank_line_not_found")
    ctx.db.execute(select(Account.id).where(Account.id == row.account_id).with_for_update(key_share=True))
    return row


def _matches(ctx: TenantContext, *conditions: Any) -> dict[UUID, list[BookLineOut]]:
    out: dict[UUID, list[BookLineOut]] = {}
    for match, line, entry in ctx.db.execute(
        select(BankMatch, JournalLine, JournalEntry)
        .join(
            JournalLine,
            (JournalLine.tenant_id == BankMatch.tenant_id) & (JournalLine.id == BankMatch.journal_line_id),
        )
        .join(
            JournalEntry,
            (JournalEntry.tenant_id == JournalLine.tenant_id) & (JournalEntry.id == JournalLine.entry_id),
        )
        .where(BankMatch.tenant_id == ctx.tenant_id, *conditions)
        .order_by(JournalEntry.number)
    ):
        out.setdefault(match.bank_line_id, []).append(_book_line(line, entry))
    return out


def _book_line(line: JournalLine, entry: JournalEntry) -> BookLineOut:
    return BookLineOut(
        id=line.id, entry_id=entry.id, posted_on=line.posted_on, number=entry.source_number,
        description=entry.description, amount=line.debit - line.credit,
    )  # fmt: skip


def match(ctx: TenantContext, line_id: UUID, journal_line_ids: Sequence[UUID]) -> None:
    line = _lock_line(ctx, line_id)
    if _matches(ctx, BankMatch.bank_line_id == line.id):
        raise Conflict("This line is matched already", code="already_matched")
    rows = ctx.db.execute(
        _book_lines(ctx, line.account_id).where(JournalLine.id.in_(set(journal_line_ids)))
    ).all()
    if len(rows) != len(set(journal_line_ids)):
        raise Conflict("One of these is matched already or of another account", code="already_matched")
    if sum((j.debit - j.credit for j, _ in rows), ZERO) != line.amount:
        raise Conflict("The amounts are not equal", code="amounts_differ")
    ctx.db.add_all(
        BankMatch(tenant_id=ctx.tenant_id, journal_line_id=j.id, bank_line_id=line.id, matched_by=ctx.user_id)
        for j, _ in rows
    )
    ctx.db.flush()
    record(ctx, "bank.matched", "bank_line", line.id, {"amount": str(line.amount), "lines": len(rows)})


def unmatch(ctx: TenantContext, line_id: UUID) -> None:
    line = _lock_line(ctx, line_id)
    gone = ctx.db.execute(
        delete(BankMatch)
        .where(BankMatch.tenant_id == ctx.tenant_id, BankMatch.bank_line_id == line.id)
        .returning(BankMatch.journal_line_id)
    ).all()
    if not gone:
        raise Conflict("This line is not matched", code="not_matched")
    record(ctx, "bank.unmatched", "bank_line", line.id, {"amount": str(line.amount)})


def bank_lines(
    ctx: TenantContext, account_id: UUID, *, open_only: bool, limit: int = 200
) -> list[BankLineOut]:
    """The latest first. Open ones come with lines of the books of the same amount within five days."""
    account = money_account(ctx, account_id)
    stmt = select(BankLine).where(BankLine.tenant_id == ctx.tenant_id, BankLine.account_id == account.id)
    if open_only:
        known = select(BankMatch.bank_line_id).where(BankMatch.tenant_id == ctx.tenant_id)
        stmt = stmt.where(BankLine.id.not_in(known))
    rows = (
        ctx.db.execute(
            stmt.order_by(BankLine.booked_on.desc(), BankLine.position.desc(), BankLine.id).limit(limit)
        )
        .scalars()
        .all()
    )
    matched = _matches(ctx, BankMatch.bank_line_id.in_([r.id for r in rows]))
    open_ = [r for r in rows if r.id not in matched]
    offers: dict[Decimal, list[BookLineOut]] = {}
    if open_:
        first, last = min(r.booked_on for r in open_), max(r.booked_on for r in open_)
        for line, entry in ctx.db.execute(
            _book_lines(ctx, account.id).where(
                NET.in_({r.amount for r in open_}), JournalLine.posted_on.between(first - NEAR, last + NEAR)
            )
        ):
            offers.setdefault(line.debit - line.credit, []).append(_book_line(line, entry))
    return [
        BankLineOut(
            id=r.id, booked_on=r.booked_on, amount=r.amount, reference=r.reference, description=r.description,
            matched=matched.get(r.id, []),
            suggestions=[] if r.id in matched else sorted(
                (o for o in offers.get(r.amount, []) if abs(o.posted_on - r.booked_on) <= NEAR),
                key=lambda o: abs(o.posted_on - r.booked_on),
            )[:5],
        )
        for r in rows
    ]  # fmt: skip


def position(ctx: TenantContext, account_id: UUID, day: date) -> BankPosition:
    """Balance of the books, less what the statement does not know, plus what the books do not know."""
    account = money_account(ctx, account_id)
    mine = (
        JournalLine.tenant_id == ctx.tenant_id,
        JournalLine.account_id == account.id,
        JournalLine.posted_on <= day,
    )
    book = ctx.db.execute(select(func.coalesce(func.sum(NET), 0)).where(*mine)).scalar_one()
    of = (BankLine.tenant_id == ctx.tenant_id, BankLine.account_id == account.id, BankLine.booked_on <= day)
    statement = ctx.db.execute(
        select(BankLine.balance)
        .where(*of, BankLine.balance.is_not(None))
        .order_by(BankLine.booked_on.desc(), BankLine.created_at.desc(), BankLine.position.desc())
        .limit(1)
    ).scalar_one_or_none()
    # A line of the books counts as known only if the statement shows it by that day.
    known = (
        select(BankMatch.journal_line_id)
        .join(BankLine, (BankLine.tenant_id == BankMatch.tenant_id) & (BankLine.id == BankMatch.bank_line_id))
        .where(BankMatch.tenant_id == ctx.tenant_id, BankLine.booked_on <= day)
    )
    explained = (
        select(BankMatch.bank_line_id)
        .join(
            JournalLine,
            (JournalLine.tenant_id == BankMatch.tenant_id) & (JournalLine.id == BankMatch.journal_line_id),
        )
        .where(BankMatch.tenant_id == ctx.tenant_id, JournalLine.posted_on <= day)
    )
    only_books = ctx.db.execute(
        select(func.coalesce(func.sum(NET), 0)).where(*mine, JournalLine.id.not_in(known))
    ).scalar_one()
    only_bank = ctx.db.execute(
        select(func.coalesce(func.sum(BankLine.amount), 0)).where(*of, BankLine.id.not_in(explained))
    ).scalar_one()
    rows = ctx.db.execute(_book_lines(ctx, account.id).where(JournalLine.posted_on <= day).limit(200)).all()
    return BankPosition(
        account_id=account.id, account=account.name, day=day, book_balance=book, statement_balance=statement,
        only_in_books=only_books, only_on_statement=only_bank,
        unexplained=None if statement is None else statement - (book - only_books + only_bank),
        open_book_lines=[_book_line(line, entry) for line, entry in rows],
    )  # fmt: skip
