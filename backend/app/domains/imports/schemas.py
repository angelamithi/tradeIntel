from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, ClassVar, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.domains.access.schemas import Reason
from app.domains.catalogue.schemas import HsCode, Out
from app.domains.purchasing.schemas import Amount, Rate
from app.domains.sourcing.schemas import Line, Quantity
from app.domains.tenancy.schemas import Currency, PatchModel, Version

Mode = Literal["sea", "air", "road", "rail", "courier", "local"]
Status = Literal["planned", "in_transit", "arrived", "cleared", "delivered", "closed", "cancelled"]
EventKind = Literal[
    "booked", "departed", "transhipped", "delayed", "arrived", "customs_entry", "customs_query",
    "customs_released", "delivered", "note",
]  # fmt: skip
CostKind = Literal[
    "origin_handling", "freight", "insurance", "duty", "levy", "vat", "clearance", "port_charges",
    "local_transport", "bank_fees", "inspection", "other",
]  # fmt: skip
Allocation = Literal["value", "quantity", "weight", "volume"]
Treatment = Literal["absorb", "expense"]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]


class ShipmentIn(BaseModel):
    mode: Mode
    carrier: Line = ""
    transport_reference: Line = ""
    containers: Line = ""
    customs_reference: Line = ""
    origin: Line = ""
    destination: Line = ""
    expected_departure: date | None = None
    expected_arrival: date | None = None

    @model_validator(mode="after")
    def _order(self) -> Self:
        if (
            self.expected_departure
            and self.expected_arrival
            and self.expected_arrival < self.expected_departure
        ):
            raise ValueError("the shipment cannot arrive before it leaves")
        return self


class ShipmentPatch(PatchModel):
    CLEARABLE: ClassVar = frozenset({"expected_departure", "expected_arrival"})

    mode: Mode | None = None
    carrier: Line | None = None
    transport_reference: Line | None = None
    containers: Line | None = None
    customs_reference: Line | None = None
    origin: Line | None = None
    destination: Line | None = None
    expected_departure: date | None = None
    expected_arrival: date | None = None


class ShipmentItemIn(BaseModel):
    order_item_id: UUID
    quantity: Quantity  # Base units
    weight_kg: Quantity | None = None
    volume_m3: Quantity | None = None


class ShipmentItemsPut(BaseModel):
    version: Version
    items: Annotated[list[ShipmentItemIn], Field(max_length=300)]

    @model_validator(mode="after")
    def _once(self) -> Self:
        if len({i.order_item_id for i in self.items}) != len(self.items):
            raise ValueError("each order line can be listed once")
        return self


class EventIn(BaseModel):
    kind: EventKind
    occurred_on: date
    place: Line = ""
    note: Line = ""


class EventOut(BaseModel):
    id: UUID
    kind: str
    occurred_on: date
    place: str
    note: str
    recorded_by_name: str
    created_at: datetime
    voided_at: datetime | None
    void_reason: str | None


class ShipmentItemOut(BaseModel):
    id: UUID
    order_id: UUID
    order_number: str
    supplier_name: str
    order_item_id: UUID
    variant_id: UUID
    product: str
    base_unit_code: str
    quantity: Decimal
    weight_kg: Decimal | None
    volume_m3: Decimal | None
    received: Decimal
    rejected: Decimal
    # Sent but not accepted, once the shipment was delivered
    short: Decimal | None


class ShipmentRow(BaseModel):
    id: UUID
    number: str
    mode: str
    status: Status
    customs_status: str
    carrier: str
    transport_reference: str
    origin: str
    destination: str
    expected_arrival: date | None
    arrived_on: date | None
    is_late: bool
    orders: list[str]
    created_at: datetime


class ShipmentOut(ShipmentRow):
    version: int
    containers: str
    customs_reference: str
    expected_departure: date | None
    departed_on: date | None
    delivered_on: date | None
    costing_open: bool
    items: list[ShipmentItemOut]
    events: list[EventOut]


class CostIn(BaseModel):
    kind: CostKind
    description: Label
    stage: Literal["estimate", "actual"]
    replaces_id: UUID | None = None
    order_id: UUID | None = None
    amount: Amount
    currency: Currency
    # Base currency for one unit. Left out: the rate in force on that day
    exchange_rate: Rate | None = None
    recoverable: bool = False
    allocation: Allocation = "value"
    incurred_on: date
    evidence: Line = ""
    outside_terms_note: Reason | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.stage == "actual" and not self.evidence:
            raise ValueError("a real cost needs its invoice or entry number")
        if self.stage == "estimate" and self.replaces_id:
            raise ValueError("only a real cost can settle an estimate")
        if self.recoverable and self.kind not in ("vat", "other"):
            raise ValueError("only tax can be marked as recoverable")
        return self


class CostOut(BaseModel):
    id: UUID
    kind: str
    description: str
    stage: str
    replaces_id: UUID | None
    order_id: UUID | None
    order_number: str | None
    amount: Decimal
    currency: str
    exchange_rate: Decimal
    base_amount: Decimal
    recoverable: bool
    allocation: str
    incurred_on: date
    evidence: str
    outside_terms_note: str | None
    is_settled: bool  # An estimate for which the real cost is known
    voided_at: datetime | None
    void_reason: str | None
    created_at: datetime


class GoodsRatesIn(BaseModel):
    """Rates used instead of those in force on arrival, for example the rate really paid."""

    version: Version
    rates: Annotated[dict[Currency, Rate], Field(max_length=10)]
    note: Line = ""

    @model_validator(mode="after")
    def _why(self) -> Self:
        if self.rates and len(self.note) < 5:
            raise ValueError("say where these rates come from")
        return self


class CostingCharge(BaseModel):
    id: UUID
    kind: str
    description: str
    stage: str
    amount: Decimal
    allocation: str
    order_number: str | None


class CostingLine(BaseModel):
    shipment_item_id: UUID
    variant_id: UUID
    product: str
    base_unit_code: str
    order_number: str
    order_currency: str
    exchange_rate: Decimal
    shipped: Decimal
    accepted: Decimal | None
    goods: Decimal
    charges: Decimal
    shares: dict[UUID, Decimal]
    total: Decimal
    loss_percent: Decimal
    written_off: Decimal
    inventory_value: Decimal
    unit_cost: Decimal | None
    previous_unit_cost: Decimal | None
    previous_inventory_value: Decimal | None


class Reconciliation(BaseModel):
    kind: str
    estimated: Decimal
    actual: Decimal
    difference: Decimal


class Costing(BaseModel):
    """Worked out from what is recorded now. `blockers` must be empty before it can be submitted."""

    formula_version: int
    base_currency: str
    loss_treatment: Treatment
    is_preliminary: bool
    blockers: list[str]
    needs_loss_note: bool
    goods: Decimal
    charges: Decimal
    total: Decimal
    written_off: Decimal
    recoverable: Decimal
    cash_needed: Decimal  # Goods, charges and recoverable tax
    lines: list[CostingLine]
    components: list[CostingCharge]
    reconciliation: list[Reconciliation]


class SubmitCostingIn(BaseModel):
    loss_treatment: Treatment = "absorb"
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    total: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]  # As shown on screen


class LandedCostRow(BaseModel):
    id: UUID
    shipment_id: UUID
    shipment_number: str
    version: int
    status: Literal["submitted", "approved", "rejected", "superseded"]
    total: Decimal
    base_currency: str
    submitted_by_name: str
    can_decide: bool
    created_at: datetime
    decided_by_name: str | None
    decided_at: datetime | None
    decision_note: str | None
    note: str


class LandedCostOut(LandedCostRow):
    costing: Costing


class RateIn(BaseModel):
    hs_code: HsCode | None = None
    kind: Literal["duty", "levy", "vat"]
    name: Label
    percent: Annotated[Decimal, Field(ge=0, le=1000, max_digits=8, decimal_places=4)]
    basis: Literal["customs_value", "customs_value_and_charges"]
    effective_from: date
    effective_to: date | None = None
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)]

    @model_validator(mode="after")
    def _dates(self) -> Self:
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("the rate cannot end before it starts")
        return self


class ChargeRateOut(Out):
    id: UUID
    hs_code: str | None
    kind: str
    name: str
    percent: Decimal
    basis: str
    effective_from: date
    effective_to: date | None
    source: str
    created_at: datetime
    withdrawn_at: datetime | None


class EstimatedCharge(BaseModel):
    kind: str
    name: str
    amount: Decimal
    details: list[str]


class ChargeEstimate(BaseModel):
    """A planning aid from the rates the organisation entered. Customs decides what is really due."""

    on_date: date
    base_currency: str
    customs_value: Decimal
    charges: list[EstimatedCharge]
    without_hs_code: list[str]
    without_duty_rate: list[str]
