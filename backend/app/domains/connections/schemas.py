from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, StringConstraints

from app.domains.sales.schemas import Method, Money, TaxCode
from app.domains.tenancy.schemas import Name

AuthorityCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9._-]{1,40}$")]


class FiscalOut(BaseModel):
    is_active: bool
    provider: str | None
    is_sandbox: bool  # Nothing is sent to an authority
    can_activate: bool
    tax_codes: dict[str, str | None]  # Our code to that of the authority
    products_without_code: list[str]


class FiscalSwitchIn(BaseModel):
    is_active: bool


class FiscalCodeIn(BaseModel):
    """Either a tax code or a product."""

    tax_code: TaxCode | None = None
    variant_id: UUID | None = None
    code: AuthorityCode | None  # Null removes it


class SubmissionOut(BaseModel):
    id: UUID
    invoice_id: UUID | None
    credit_note_id: UUID | None
    document_number: str
    is_sandbox: bool
    status: Literal["pending", "accepted", "failed"]
    attempts: int
    problem: str | None
    missing: list[str]
    reference: str | None
    created_at: datetime
    answered_at: datetime | None


class ConnectionIn(BaseModel):
    name: Name
    method: Method = "mpesa"
    money_account_id: UUID | None = None


class ConnectionOut(BaseModel):
    id: UUID
    name: str
    provider: str
    is_sandbox: bool
    method: Method
    is_active: bool
    created_by_name: str
    created_at: datetime
    address: str  # Where the provider sends its messages


class ConnectionCreated(ConnectionOut):
    secret: str  # Shown once


class SimulateIn(BaseModel):
    amount: Money
    account_reference: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""


class NoticeOut(BaseModel):
    id: UUID
    connection_name: str
    is_sandbox: bool
    transaction_id: str
    amount: Decimal
    currency: str
    account_reference: str
    paid_at: datetime
    status: Literal["received", "recorded", "ignored"]
    problem: str | None
    payment_number: str | None
    created_at: datetime


class AssignIn(BaseModel):
    customer_id: UUID
