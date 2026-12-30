from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.domains.access.schemas import Reason
from app.domains.sourcing.schemas import Line, Quantity
from app.domains.tenancy.schemas import Name, Version

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Pin = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=30)]
Prefix = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9]{1,8}$")
]
TaxCode = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9]{1,10}$")
]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=6, decimal_places=3)]
PriceValue = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=4)]
Money = Annotated[Decimal, Field(gt=0, max_digits=16, decimal_places=2)]
Limit = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=2)]
Fiscal = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=80)]
Method = Literal["cash", "mpesa", "bank", "cheque", "other"]
QuoteStatus = Literal["draft", "sent", "ordered", "declined", "cancelled"]
SalesOrderStatus = Literal["draft", "submitted", "confirmed", "completed", "cancelled"]
DeliveryStatus = Literal["picking", "packed", "dispatched", "delivered", "cancelled"]
ApprovalReason = Literal["on_hold", "overdue", "credit_limit", "discount", "price"]


class SettingsIn(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    legal_name: Name
    address: Text = ""
    tax_pin: Pin = ""
    phone: Line = ""
    email: Line = ""
    payment_details: Text = ""
    footer: Text = ""
    charges_tax: bool = False
    default_tax_code: TaxCode | None = None
    max_discount_percent: Percent = Decimal(0)
    quote_days: Annotated[int, Field(ge=1, le=365)] = 14
    invoice_prefix: Prefix = "INV"
    credit_prefix: Prefix = "CRN"
    version: Annotated[int, Field(ge=0)]

    @model_validator(mode="after")
    def _prefixes(self) -> Self:
        if self.invoice_prefix == self.credit_prefix:
            raise ValueError("invoices and credit notes need different prefixes")
        return self


class SettingsOut(SettingsIn):
    legal_name: str
    is_ready: bool  # False until somebody entered who sells


class TaxRateIn(BaseModel):
    code: TaxCode
    name: Name
    percent: Percent
    effective_from: date
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)]


class TaxRateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    percent: Decimal
    effective_from: date
    source: str
    withdrawn_at: datetime | None


class ProductTaxIn(BaseModel):
    variant_id: UUID
    tax_code: TaxCode | None


class PriceListIn(BaseModel):
    name: Name
    includes_tax: bool
    is_default: bool = False


class PriceListPatch(BaseModel):
    name: Name | None = None
    is_default: Literal[True] | None = None
    is_active: bool | None = None


class PriceListOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    includes_tax: bool
    is_default: bool
    is_active: bool


class PriceIn(BaseModel):
    variant_id: UUID
    unit_code: Annotated[str, Field(max_length=20)]
    units_per_pack: Quantity | None = None
    price: PriceValue | None  # Null takes it off the list
    effective_from: date


class PriceOut(BaseModel):
    variant_id: UUID
    product: str
    sku: str
    base_unit_code: str
    unit_code: str
    units_per_pack: Decimal
    price: Decimal | None  # Null: not on the list yet
    effective_from: date
    next_price: Decimal | None
    next_from: date | None
    tax_code: str | None
    unit_cost: Decimal | None  # Of one such unit today. Null without the right to see costs
    margin_percent: Decimal | None


class TermsIn(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    billing_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    tax_pin: Pin = ""
    billing_address: Text = ""
    price_list_id: UUID | None = None
    payment_days: Annotated[int, Field(ge=0, le=365)] = 0
    credit_limit: Limit = Decimal(0)
    on_hold: bool = False
    version: Annotated[int, Field(ge=0)]


class AccountOut(BaseModel):
    """Terms and position of a customer."""

    customer_id: UUID
    customer_name: str
    terms: TermsIn
    price_list_name: str | None
    open_invoices: Decimal
    overdue: Decimal
    unallocated: Decimal  # Payments not yet used for an invoice
    balance: Decimal  # Open invoices less unallocated payments
    uninvoiced: Decimal  # Delivered, not yet invoiced
    undelivered: Decimal  # Confirmed orders, not yet delivered
    credit_left: Decimal


class LineIn(BaseModel):
    variant_id: UUID
    unit_code: Annotated[str, Field(max_length=20)]
    units_per_pack: Quantity | None = None
    quantity: Quantity
    unit_price: PriceValue | None = None  # Null: the price on the customer's list
    discount_percent: Percent = Decimal(0)


Lines = Annotated[list[LineIn], Field(min_length=1, max_length=100)]


class QuotationIn(BaseModel):
    customer_id: UUID
    valid_until: date | None = None
    note: Text = ""
    items: Lines


class QuotationPut(BaseModel):
    version: Version
    valid_until: date
    note: Text = ""
    items: Lines


class ConvertIn(BaseModel):
    warehouse_id: UUID
    deliver_to: Text = ""
    customer_reference: Line = ""


class SalesOrderIn(BaseModel):
    customer_id: UUID
    warehouse_id: UUID
    customer_reference: Line = ""
    deliver_to: Text = ""
    note: Text = ""
    items: Lines


class SalesOrderPut(BaseModel):
    version: Version
    warehouse_id: UUID
    customer_reference: Line = ""
    deliver_to: Text = ""
    note: Text = ""
    items: Lines


class VersionIn(BaseModel):
    version: Version


class LineOut(BaseModel):
    id: UUID
    variant_id: UUID
    product: str
    sku: str
    base_unit_code: str
    unit_code: str
    units_per_pack: Decimal
    quantity: Decimal
    unit_price: Decimal
    list_price: Decimal | None
    discount_percent: Decimal
    tax_code: str | None
    tax_percent: Decimal
    net: Decimal
    tax: Decimal
    total: Decimal


class QuotationRow(BaseModel):
    id: UUID
    number: str
    customer_id: UUID
    customer_name: str
    status: QuoteStatus
    is_expired: bool
    valid_until: date
    created_at: datetime
    created_by_name: str


class QuotationOut(QuotationRow):
    includes_tax: bool
    note: str
    close_reason: str | None
    version: int
    currency: str
    net: Decimal
    tax: Decimal
    total: Decimal
    items: list[LineOut]
    order_id: UUID | None
    order_number: str | None


class SalesOrderLineOut(LineOut):
    """Quantities below are base units."""

    ordered: Decimal
    reserved: Decimal
    picking: Decimal
    delivered: Decimal  # Left the warehouse
    returned: Decimal
    missing: Decimal  # Ordered, but nothing reserved yet
    invoiced: Decimal
    to_invoice: Decimal
    to_credit: Decimal  # Returned after it was invoiced, credit note missing


class SalesOrderRow(BaseModel):
    id: UUID
    number: str
    customer_id: UUID
    customer_name: str
    warehouse_id: UUID
    warehouse_name: str
    status: SalesOrderStatus
    created_at: datetime
    created_by_name: str


class LinkOut(BaseModel):
    id: UUID
    number: str
    status: str


class SalesOrderOut(SalesOrderRow):
    quotation_id: UUID | None
    quotation_number: str | None
    includes_tax: bool
    payment_days: int
    customer_reference: str
    deliver_to: str
    note: str
    reasons: list[ApprovalReason]
    credit_released: bool
    closed_short: bool
    decided_by_name: str | None
    decision_note: str | None
    version: int
    currency: str
    net: Decimal
    tax: Decimal
    total: Decimal
    expected_margin: Decimal | None  # At today's cost of the stock. Null without the right to see costs
    can_approve: bool
    can_release: bool
    items: list[SalesOrderLineOut]
    deliveries: list[LinkOut]
    invoices: list[LinkOut]


class PickLine(BaseModel):
    order_item_id: UUID
    product: str
    sku: str
    base_unit_code: str
    reserved: Decimal
    missing: Decimal


class PickOut(BaseModel):
    """For the warehouse: what to pick for whom, without prices."""

    order_id: UUID
    order_number: str
    customer_name: str
    deliver_to: str
    warehouse_id: UUID
    warehouse_name: str
    confirmed_at: datetime
    lines: list[PickLine]


class DeliveryPart(BaseModel):
    order_item_id: UUID
    quantity: Quantity  # Base units


class DeliveryIn(BaseModel):
    order_id: UUID
    items: Annotated[list[DeliveryPart], Field(min_length=1, max_length=100)] | None = (
        None  # Null: all reserved
    )

    @model_validator(mode="after")
    def _once(self) -> Self:
        if self.items and len({i.order_item_id for i in self.items}) != len(self.items):
            raise ValueError("name each line once")
        return self


class DispatchIn(BaseModel):
    carrier: Line = ""


class DeliveredIn(BaseModel):
    delivered_on: date
    received_by_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None
    note: Line = ""


class DeliveryItemOut(BaseModel):
    id: UUID
    order_item_id: UUID
    variant_id: UUID
    product: str
    sku: str
    base_unit_code: str
    batch_number: str
    bin_code: str
    quantity: Decimal
    returned: Decimal


class DeliveryRow(BaseModel):
    id: UUID
    number: str
    order_id: UUID
    order_number: str
    customer_name: str
    warehouse_id: UUID
    warehouse_name: str
    status: DeliveryStatus
    created_at: datetime
    dispatched_at: datetime | None


class ReturnOut(BaseModel):
    id: UUID
    number: str
    reason: str
    created_by_name: str
    created_at: datetime
    lines: list[str]


class DeliveryOut(DeliveryRow):
    deliver_to: str
    customer_reference: str
    created_by_name: str
    packed_by_name: str | None
    dispatched_by_name: str | None
    carrier: str | None
    delivered_on: date | None
    received_by_name: str | None
    delivery_note: str | None
    cancel_reason: str | None
    can_manage: bool
    items: list[DeliveryItemOut]
    returns: list[ReturnOut]


class ReturnPart(BaseModel):
    delivery_item_id: UUID
    quantity: Quantity


class ReturnIn(BaseModel):
    reason: Reason
    items: Annotated[list[ReturnPart], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def _once(self) -> Self:
        if len({i.delivery_item_id for i in self.items}) != len(self.items):
            raise ValueError("name each line once")
        return self


class InvoiceIn(BaseModel):
    order_id: UUID
    total: Decimal  # As shown before. A difference is refused


class FiscalIn(BaseModel):
    reference: Fiscal


class InvoiceLineOut(BaseModel):
    id: UUID | None
    variant_id: UUID
    description: str
    unit_code: str
    units_per_pack: Decimal
    quantity: Decimal  # In the unit of the price
    unit_price: Decimal
    discount_percent: Decimal
    tax_code: str | None
    tax_percent: Decimal
    net: Decimal
    tax: Decimal
    total: Decimal
    credited: Decimal  # With tax, also what waits for approval
    base_quantity: Decimal
    base_quantity_credited: Decimal


class InvoicePreview(BaseModel):
    currency: str
    includes_tax: bool
    due_on: date
    net: Decimal
    tax: Decimal
    total: Decimal
    items: list[InvoiceLineOut]


class InvoiceRow(BaseModel):
    id: UUID
    number: str
    order_id: UUID
    customer_id: UUID
    customer_name: str
    issued_on: date
    due_on: date
    currency: str
    total: Decimal
    open: Decimal
    is_overdue: bool
    fiscal_reference: str | None
    created_at: datetime


class CreditNoteRow(BaseModel):
    id: UUID
    number: str | None
    invoice_id: UUID
    invoice_number: str
    customer_id: UUID
    customer_name: str
    status: Literal["submitted", "issued", "rejected"]
    reason: str
    currency: str
    net: Decimal
    tax: Decimal
    total: Decimal
    issued_on: date | None
    fiscal_reference: str | None
    created_by_name: str
    created_at: datetime
    decision_note: str | None
    can_decide: bool
    lines: list[str]


class SettledOut(BaseModel):
    payment_id: UUID
    number: str
    received_on: date
    amount: Decimal


class InvoiceOut(InvoiceRow):
    order_number: str
    net: Decimal
    tax: Decimal
    paid: Decimal
    credited: Decimal
    includes_tax: bool
    cost: Decimal | None
    items: list[InvoiceLineOut]
    credit_notes: list[CreditNoteRow]
    payments: list[SettledOut]


class CreditPart(BaseModel):
    """Either a quantity, or an amount with tax for a price reduction."""

    invoice_item_id: UUID
    quantity: Quantity | None = None  # Base units
    amount: Money | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.quantity is None) == (self.amount is None):
            raise ValueError("give a quantity or an amount")
        return self


class CreditNoteIn(BaseModel):
    invoice_id: UUID
    reason: Reason
    items: Annotated[list[CreditPart], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def _once(self) -> Self:
        if len({i.invoice_item_id for i in self.items}) != len(self.items):
            raise ValueError("name each line once")
        return self


class AllocationIn(BaseModel):
    invoice_id: UUID
    amount: Money


Allocations = Annotated[list[AllocationIn], Field(max_length=100)]


class CustomerPaymentIn(BaseModel):
    customer_id: UUID
    amount: Money
    method: Method
    reference: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=60)] = ""
    received_on: date
    money_account_id: UUID | None = None  # Null: the account of the method
    note: Line = ""
    allocations: Allocations | None = None  # Null: the oldest invoices first

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.method != "cash" and not self.reference:
            raise ValueError("enter the reference of the payment")
        return self


class AllocateIn(BaseModel):
    allocations: Allocations | None = None


class CustomerPaymentOut(BaseModel):
    id: UUID
    number: str
    customer_id: UUID
    customer_name: str
    currency: str
    amount: Decimal
    unallocated: Decimal
    refunded: Decimal
    method: Method
    reference: str
    received_on: date
    note: str
    created_by_name: str
    created_at: datetime
    reversed_at: datetime | None
    reversal_reason: str | None
    invoices: list[str]


class StatementLine(BaseModel):
    day: date
    kind: Literal["invoice", "credit_note", "payment", "reversal", "refund"]
    number: str
    id: UUID
    amount: Decimal  # Positive: the customer owes more
    balance: Decimal


class StatementOut(BaseModel):
    customer_name: str
    currency: str
    from_day: date
    to_day: date
    opening: Decimal
    closing: Decimal
    lines: list[StatementLine]


class AgeRow(BaseModel):
    customer_id: UUID
    customer_name: str
    not_due: Decimal
    days_1_30: Decimal
    days_31_60: Decimal
    days_61_90: Decimal
    days_over_90: Decimal
    total: Decimal
    unallocated: Decimal
