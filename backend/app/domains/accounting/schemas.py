from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.domains.access.schemas import Reason
from app.domains.sales.schemas import Limit, Money
from app.domains.tenancy.schemas import Name

AccountType = Literal["asset", "liability", "equity", "income", "cost_of_sales", "expense", "other"]
Code = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{3,8}$")]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)]
Signed = Annotated[Decimal, Field(max_digits=16, decimal_places=2)]
Rate = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=8)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]


class Waiting(BaseModel):
    number: str
    problem: str


class BooksOut(BaseModel):
    started: bool
    year_starts_in: int | None = None
    posted_until: datetime | None = None
    waiting: list[Waiting] = []
    open_from: date | None = None  # Days before belong to closed months


class StartIn(BaseModel):
    year_starts_in: Annotated[int, Field(ge=1, le=12)] = 1


class AccountIn(BaseModel):
    code: Code
    name: Name
    type: AccountType
    is_money: bool = False

    @model_validator(mode="after")
    def _money(self) -> Self:
        if self.is_money and self.type != "asset":
            raise ValueError("an account that holds money is an asset")
        return self


class AccountPatch(BaseModel):
    name: Name | None = None
    is_active: bool | None = None


class LedgerAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    type: AccountType
    is_money: bool
    role: str | None
    is_control: bool
    is_active: bool
    balance: Decimal | None = None  # Debit less credit, today


class EntryLineOut(BaseModel):
    account_id: UUID
    code: str
    account: str
    debit: Decimal
    credit: Decimal


class EntryOut(BaseModel):
    id: UUID
    number: int
    posted_on: date
    source_date: date
    source_kind: str
    source_id: UUID
    source_number: str
    description: str
    created_by_name: str | None
    approved_by_name: str | None
    created_at: datetime
    lines: list[EntryLineOut]


class JournalLineIn(BaseModel):
    account_id: UUID
    amount: Signed  # Debit positive, credit negative
    branch_id: UUID | None = None


class JournalIn(BaseModel):
    entry_on: date
    description: Text
    lines: Annotated[list[JournalLineIn], Field(min_length=2, max_length=50)]

    @model_validator(mode="after")
    def _balanced(self) -> Self:
        if any(x.amount == 0 for x in self.lines):
            raise ValueError("each line needs an amount")
        if sum(x.amount for x in self.lines) != 0:
            raise ValueError("debit and credit must be equal")
        return self


class ReverseIn(BaseModel):
    entry_on: date
    reason: Reason


class JournalOut(BaseModel):
    id: UUID
    number: str
    entry_on: date
    description: str
    status: Literal["submitted", "approved", "rejected"]
    created_by_name: str
    created_at: datetime
    decided_by_name: str | None
    decision_note: str | None
    can_decide: bool
    lines: list[EntryLineOut]


class MonthOut(BaseModel):
    month: date
    status: Literal["open", "closed"]
    changed_by_name: str | None
    changed_at: datetime | None
    reason: str | None
    can_close: bool
    can_reopen: bool


class ExpenseIn(BaseModel):
    branch_id: UUID | None = None
    account_id: UUID
    payee: Name
    description: Text
    reference: Reference = ""
    expense_on: date
    due_on: date | None = None
    net: Money  # With any tax that cannot be claimed back
    tax: Limit = Decimal(0)  # Only what can be claimed back


class ExpenseOut(BaseModel):
    id: UUID
    number: str
    branch_id: UUID | None
    branch_name: str | None
    account_id: UUID
    account: str
    payee: str
    description: str
    reference: str
    expense_on: date
    due_on: date
    net: Decimal
    tax: Decimal
    total: Decimal
    open: Decimal
    status: Literal["submitted", "approved", "rejected", "voided"]
    created_by_name: str
    created_at: datetime
    decided_by_name: str | None
    decision_note: str | None
    can_decide: bool


class DisbursementIn(BaseModel):
    expense_id: UUID | None = None
    cost_id: UUID | None = None
    amount: Money  # In the currency of the cost
    exchange_rate: Rate | None = None  # Null: the rate in force on that day
    money_account_id: UUID
    paid_on: date
    reference: Reference = ""

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.expense_id is None) == (self.cost_id is None):
            raise ValueError("name an expense or a cost of a shipment")
        return self


class DisbursementOut(BaseModel):
    id: UUID
    number: str
    paid_for: str
    expense_id: UUID | None
    shipment_id: UUID | None
    amount: Decimal
    currency: str
    base_amount: Decimal
    money_account: str
    paid_on: date
    reference: str
    created_by_name: str
    created_at: datetime
    reversed_at: datetime | None
    reversal_reason: str | None


class PayableOut(BaseModel):
    kind: Literal["order", "cost", "expense"]
    id: UUID  # Of the order, cost or expense
    number: str
    payee: str
    description: str
    shipment_id: UUID | None
    day: date  # Due, or when it was incurred if no due date is known
    has_due_date: bool
    currency: str
    amount: Decimal
    paid: Decimal
    open: Decimal  # Negative: paid in advance
    base_open: Decimal | None  # Null without an exchange rate


class RefundIn(BaseModel):
    payment_id: UUID
    amount: Money
    money_account_id: UUID
    paid_on: date
    reference: Reference = ""
    reason: Reason


class RefundOut(BaseModel):
    id: UUID
    number: str
    payment_id: UUID
    payment_number: str
    customer_id: UUID
    customer_name: str
    amount: Decimal
    money_account: str
    paid_on: date
    reference: str
    reason: str
    status: Literal["submitted", "approved", "rejected"]
    created_by_name: str
    created_at: datetime
    decision_note: str | None
    can_decide: bool


# --- Bank -----------------------------------------------------------------------------------------------


class StatementIn(BaseModel):
    """A statement as text with columns. The person says which column is what."""

    account_id: UUID
    content: Annotated[str, Field(min_length=1, max_length=700_000)]
    delimiter: Literal[",", ";", "\t"] = ","
    skip_rows: Annotated[int, Field(ge=0, le=50)] = 1
    date_column: Annotated[int, Field(ge=0, le=50)]
    date_format: Literal["ymd", "dmy", "mdy"] = "dmy"
    amount_column: Annotated[int, Field(ge=0, le=50)] | None = None  # Signed
    in_column: Annotated[int, Field(ge=0, le=50)] | None = None
    out_column: Annotated[int, Field(ge=0, le=50)] | None = None
    reference_column: Annotated[int, Field(ge=0, le=50)] | None = None
    description_column: Annotated[int, Field(ge=0, le=50)] | None = None
    balance_column: Annotated[int, Field(ge=0, le=50)] | None = None

    @model_validator(mode="after")
    def _amounts(self) -> Self:
        both = self.in_column is not None and self.out_column is not None
        if (self.amount_column is None) != both:
            raise ValueError("choose one column with signs, or one for money in and one for money out")
        return self


class ImportOut(BaseModel):
    added: int
    known: int  # Already imported with an earlier statement
    matched: int  # Same reference and amount


class BookLineOut(BaseModel):
    """A line of the books on a money account."""

    id: UUID
    entry_id: UUID
    posted_on: date
    number: str
    description: str
    amount: Decimal


class BankLineOut(BaseModel):
    id: UUID
    booked_on: date
    amount: Decimal
    reference: str
    description: str
    matched: list[BookLineOut]
    suggestions: list[BookLineOut]


class MatchIn(BaseModel):
    journal_line_ids: Annotated[list[UUID], Field(min_length=1, max_length=50)]


class BankPosition(BaseModel):
    """The two balances and everything that explains the difference between them."""

    account_id: UUID
    account: str
    day: date
    book_balance: Decimal
    statement_balance: Decimal | None  # Null if the statement had no balance
    only_in_books: Decimal
    only_on_statement: Decimal
    unexplained: Decimal | None
    open_book_lines: list[BookLineOut]


# --- Reports --------------------------------------------------------------------------------------------


class ReportLine(BaseModel):
    account_id: UUID
    code: str
    account: str
    amount: Decimal
    before: Decimal | None = None


class ProfitOut(BaseModel):
    currency: str
    from_day: date
    to_day: date
    posted_until: datetime | None
    income: list[ReportLine]
    cost_of_sales: list[ReportLine]
    expenses: list[ReportLine]
    other: list[ReportLine]
    net_sales: Decimal
    cost_of_goods: Decimal
    gross_profit: Decimal
    gross_margin_percent: Decimal | None
    operating_expenses: Decimal
    operating_profit: Decimal
    other_result: Decimal
    result: Decimal
    before: dict[str, Decimal] | None  # The same totals of the period of equal length before


class BalanceSheetOut(BaseModel):
    currency: str
    day: date
    posted_until: datetime | None
    assets: list[ReportLine]
    liabilities: list[ReportLine]
    equity: list[ReportLine]
    earlier_results: Decimal
    this_year: Decimal
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity: Decimal


class TrialRow(BaseModel):
    account_id: UUID
    code: str
    account: str
    type: AccountType
    opening: Decimal
    debit: Decimal
    credit: Decimal
    closing: Decimal


class TrialOut(BaseModel):
    currency: str
    from_day: date
    to_day: date
    posted_until: datetime | None
    rows: list[TrialRow]
    debit: Decimal
    credit: Decimal


class CashGroup(BaseModel):
    name: Literal["operating", "investing", "financing"]
    lines: list[ReportLine]
    total: Decimal


class CashFlowOut(BaseModel):
    currency: str
    from_day: date
    to_day: date
    posted_until: datetime | None
    opening: Decimal
    groups: list[CashGroup]
    change: Decimal
    closing: Decimal


class TaxRow(BaseModel):
    code: str
    percent: Decimal
    net: Decimal
    tax: Decimal


class TaxOut(BaseModel):
    currency: str
    from_day: date
    to_day: date
    posted_until: datetime | None
    sales: list[TaxRow]  # Invoices less credit notes
    collected: Decimal
    to_claim: Decimal
    difference: Decimal
    documents_without_reference: int  # Invoices and credit notes without a number of the tax authority


class LedgerLine(BaseModel):
    entry_id: UUID
    number: int
    posted_on: date
    source_kind: str
    source_number: str
    description: str
    amount: Decimal
    balance: Decimal


class LedgerOut(BaseModel):
    account: LedgerAccountOut
    from_day: date
    to_day: date
    opening: Decimal
    closing: Decimal
    lines: list[LedgerLine]


class ControlRow(BaseModel):
    """An account that must equal the records it comes from."""

    account_id: UUID
    account: str
    books: Decimal
    records: Decimal
    difference: Decimal


class ControlsOut(BaseModel):
    posted_until: datetime | None
    balanced: bool  # All debits equal all credits
    rows: list[ControlRow]
