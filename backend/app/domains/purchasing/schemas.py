from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.domains.access.schemas import Reason
from app.domains.catalogue.schemas import Code
from app.domains.sourcing.schemas import Incoterm, Line, Notes, Quantity
from app.domains.tenancy.schemas import Currency, Version

Price = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=4)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=4)]
Rate = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=8)]
NotNegative = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=6)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
OrderStatus = Literal[
    "draft", "pending", "approved", "confirmed", "partially_received", "received", "closed", "cancelled"
]


class RequisitionItemIn(BaseModel):
    variant_id: UUID
    quantity: Quantity  # Base units


class RequisitionIn(BaseModel):
    reason: Reason
    needed_by: date | None = None
    items: Annotated[list[RequisitionItemIn], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def _once(self) -> Self:
        if len({i.variant_id for i in self.items}) != len(self.items):
            raise ValueError("each product can be listed once")
        return self


class RequisitionItemOut(BaseModel):
    variant_id: UUID
    product: str
    base_unit_code: str
    quantity: Decimal


class RequisitionOut(BaseModel):
    id: UUID
    number: str
    status: Literal["submitted", "approved", "rejected", "ordered", "cancelled"]
    reason: str
    needed_by: date | None
    requested_by_name: str
    is_mine: bool
    decided_by_name: str | None
    decision_note: str | None
    created_at: datetime
    items: list[RequisitionItemOut]


class DecisionIn(BaseModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class OrderItemIn(BaseModel):
    id: UUID | None = None  # Of an existing line. Left out for a new one
    variant_id: UUID
    quote_id: UUID | None = None
    unit_code: Code
    units_per_pack: Quantity | None = None
    quantity: Quantity
    unit_price: Price


class OrderBase(BaseModel):
    currency: Currency
    discount: Price = Decimal(0)
    incoterm: Incoterm
    named_place: Line = ""
    payment_terms: Line = ""
    deposit_percent: Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)] | None = None
    expected_on: date | None = None
    notes: Notes = ""
    items: Annotated[list[OrderItemIn], Field(min_length=1, max_length=200)]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.incoterm != "LOCAL" and not self.named_place:
            raise ValueError("an Incoterm needs its named place")
        if len({i.variant_id for i in self.items}) != len(self.items):
            raise ValueError("each product can be listed once")
        if self.discount > sum(i.quantity * i.unit_price for i in self.items):
            raise ValueError("the discount is higher than the order")
        return self


class OrderIn(OrderBase):
    supplier_id: UUID
    requisition_id: UUID | None = None


class OrderPut(OrderBase):
    version: Version


class VersionIn(BaseModel):
    # The version that was on screen, so that nobody decides on something they have not seen.
    version: Version


class RejectOrderIn(VersionIn):
    reason: Reason


class ConfirmIn(BaseModel):
    confirmed_on: date
    supplier_reference: Reference
    expected_on: date | None = None


class CloseIn(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class PaymentIn(BaseModel):
    kind: Literal["deposit", "balance", "refund", "credit"]  # credit: a credit note of the supplier
    amount: Amount  # Always positive. A refund is subtracted
    paid_on: date
    reference: Reference
    # Base currency for one unit. Left out: the rate in force on that day
    exchange_rate: Rate | None = None
    money_account_id: UUID | None = None  # Null: the bank
    note: Line = ""


class PaymentOut(BaseModel):
    id: UUID
    kind: str
    amount: Decimal
    exchange_rate: Decimal
    base_currency: str
    base_amount: Decimal
    paid_on: date
    reference: str
    note: str
    reverses_id: UUID | None
    is_reversed: bool
    recorded_by_name: str
    created_at: datetime


class ReceiptItemIn(BaseModel):
    order_item_id: UUID
    received: Quantity  # Base units, as counted
    rejected: NotNegative = Decimal(0)
    rejection_reason: Reason | None = None
    hold: bool = False  # Keep the accepted goods aside until they are checked
    lot: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] | None = None
    expires_on: date | None = None

    @model_validator(mode="after")
    def _rejected(self) -> Self:
        if self.rejected > self.received:
            raise ValueError("more was refused than arrived")
        if self.rejected > 0 and not self.rejection_reason:
            raise ValueError("say why goods were refused")
        return self


class ReceiptIn(BaseModel):
    order_id: UUID
    shipment_id: UUID | None = None
    warehouse_id: UUID | None = None  # Required when there is more than one
    received_on: date
    note: Line = ""
    # Accepts more than was ordered. Needs the permission purchase:over_receive
    over_receipt_reason: Reason | None = None
    items: Annotated[list[ReceiptItemIn], Field(min_length=1, max_length=200)]

    @model_validator(mode="after")
    def _once(self) -> Self:
        if len({i.order_item_id for i in self.items}) != len(self.items):
            raise ValueError("each line can be received once per receipt")
        return self


class ReceiptItemOut(BaseModel):
    id: UUID
    order_item_id: UUID
    variant_id: UUID
    product: str
    base_unit_code: str
    received: Decimal
    rejected: Decimal
    rejection_reason: str | None


class ReceiptOut(BaseModel):
    id: UUID
    number: str
    order_id: UUID
    order_number: str
    supplier_name: str
    shipment_id: UUID | None
    shipment_number: str | None
    warehouse_id: UUID | None
    warehouse_name: str | None
    in_stock: bool
    received_on: date
    note: str
    over_receipt_reason: str | None
    received_by_name: str
    voided_at: datetime | None
    void_reason: str | None
    created_at: datetime
    items: list[ReceiptItemOut]


class OrderItemOut(BaseModel):
    """Prices are null for people who may only receive goods."""

    id: UUID
    variant_id: UUID
    product: str
    sku: str
    hs_code: str | None
    unit_code: str
    units_per_pack: Decimal
    quantity: Decimal
    unit_price: Decimal | None
    line_total: Decimal | None
    base_unit_code: str
    ordered_units: Decimal
    shipped_units: Decimal
    accepted_units: Decimal
    rejected_units: Decimal
    outstanding_units: Decimal
    quote_id: UUID | None


class OrderRow(BaseModel):
    id: UUID
    number: str
    supplier_id: UUID
    supplier_name: str
    status: OrderStatus
    revision: int
    currency: str
    total: Decimal | None
    paid: Decimal | None
    balance: Decimal | None
    expected_on: date | None
    is_late: bool
    created_at: datetime


class OrderEventOut(BaseModel):
    revision: int
    kind: str
    note: str | None
    actor_name: str
    created_at: datetime
    has_snapshot: bool


class OrderOut(OrderRow):
    version: int
    requisition_id: UUID | None
    requisition_number: str | None
    discount: Decimal | None
    incoterm: str
    named_place: str
    payment_terms: str
    deposit_percent: Decimal | None
    deposit_due: Decimal | None
    notes: str
    approved_by_name: str | None
    approved_at: datetime | None
    confirmed_on: date | None
    supplier_reference: str | None
    can_approve: bool  # False for whoever prepared this revision
    items: list[OrderItemOut]
    payments: list[PaymentOut] | None
    events: list[OrderEventOut]
