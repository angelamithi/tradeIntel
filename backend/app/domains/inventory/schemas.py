from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.domains.access.schemas import Reason
from app.domains.sourcing.schemas import Line, Quantity
from app.domains.tenancy.schemas import Name, PatchModel

BinCode = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9./-]{0,19}$")
]
WarehouseCode = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9-]{2,12}$")
]
Lot = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Count = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=4)]
UnitCost = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=6)]
AdjustmentKind = Literal["opening", "found", "damage", "loss", "supplier_return", "internal_use"]


class WarehouseIn(BaseModel):
    branch_id: UUID
    code: WarehouseCode
    name: Name


class WarehousePatch(PatchModel):
    name: Name | None = None
    is_active: bool | None = None


class BinIn(BaseModel):
    code: BinCode
    is_hold: bool = False


class BinPatch(BaseModel):
    is_active: bool


class BinOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    is_hold: bool
    is_active: bool


class WarehouseOut(BaseModel):
    id: UUID
    branch_id: UUID
    branch_name: str
    code: str
    name: str
    is_active: bool
    version: int
    bins: list[BinOut]


class LevelOut(BaseModel):
    """Stock of one product in the warehouses the person may see. Values are null without the right to
    see costs."""

    variant_id: UUID
    product: str
    sku: str
    base_unit_code: str
    on_hand: Decimal
    reserved: Decimal
    blocked: Decimal  # On hold or expired, and not reserved
    available: Decimal
    in_transit: Decimal | None  # Null for people limited to some branches
    value: Decimal | None
    unit_cost: Decimal | None


class PlaceOut(BaseModel):
    batch_id: UUID
    batch_number: str
    warehouse_id: UUID
    warehouse_name: str
    bin_id: UUID
    bin_code: str
    is_hold: bool
    is_expired: bool
    received_on: date
    lot: str | None
    expires_on: date | None
    on_hand: Decimal
    reserved: Decimal


class BatchOut(BaseModel):
    id: UUID
    number: str
    source: str
    received_on: date
    lot: str | None
    expires_on: date | None
    quantity_in: Decimal
    on_hand: Decimal
    cost_status: str
    value_in: Decimal | None


class StockDetail(LevelOut):
    places: list[PlaceOut]
    batches: list[BatchOut]  # Those with goods left in a visible warehouse
    costing_method: str


class MovementOut(BaseModel):
    id: UUID
    created_at: datetime
    kind: str
    variant_id: UUID
    product: str
    base_unit_code: str
    batch_number: str
    warehouse_name: str | None
    bin_code: str | None
    quantity: Decimal
    value: Decimal | None
    expense: Decimal | None
    reference_kind: str
    reference_id: UUID
    reference_number: str
    note: str
    created_by_name: str


class MoveIn(BaseModel):
    batch_id: UUID
    from_bin_id: UUID
    to_bin_id: UUID
    quantity: Quantity
    note: Line = ""

    @model_validator(mode="after")
    def _two(self) -> Self:
        if self.from_bin_id == self.to_bin_id:
            raise ValueError("choose another bin")
        return self


class BookIn(BaseModel):
    warehouse_id: UUID
    hold: bool = False


class UnbookedOut(BaseModel):
    id: UUID
    number: str
    order_id: UUID
    order_number: str
    received_on: date
    products: list[str]


class ReservationIn(BaseModel):
    variant_id: UUID
    warehouse_id: UUID
    quantity: Quantity
    customer_id: UUID | None = None
    note: Reason
    expires_on: date


class ReservationOut(BaseModel):
    id: UUID
    number: str
    variant_id: UUID
    product: str
    base_unit_code: str
    warehouse_id: UUID
    warehouse_name: str
    quantity: Decimal
    note: str
    expires_on: date
    status: Literal["active", "released", "expired"]
    close_reason: str | None
    created_by_name: str
    created_at: datetime
    places: list[str]


class AdjustmentItemIn(BaseModel):
    """`opening` names a product and what one unit cost. All others name a batch."""

    bin_id: UUID
    quantity: Quantity
    batch_id: UUID | None = None
    variant_id: UUID | None = None
    unit_cost: UnitCost | None = None
    lot: Lot | None = None
    expires_on: date | None = None


class AdjustmentIn(BaseModel):
    warehouse_id: UUID
    kind: AdjustmentKind
    reason: Reason
    items: Annotated[list[AdjustmentItemIn], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def _shape(self) -> Self:
        opening = self.kind == "opening"
        for i in self.items:
            if opening and (i.variant_id is None or i.unit_cost is None or i.batch_id is not None):
                raise ValueError("opening stock needs a product and the cost of one unit")
            if not opening and (i.batch_id is None or i.variant_id or i.unit_cost is not None or i.lot):
                raise ValueError("choose the batch")
        if not opening and len({(i.batch_id, i.bin_id) for i in self.items}) != len(self.items):
            raise ValueError("name each batch and bin once")
        return self


class AdjustmentItemOut(BaseModel):
    variant_id: UUID
    product: str
    base_unit_code: str
    batch_number: str | None
    bin_code: str
    quantity: Decimal
    unit_cost: Decimal | None


class AdjustmentOut(BaseModel):
    id: UUID
    number: str
    warehouse_id: UUID
    warehouse_name: str
    kind: AdjustmentKind
    reason: str
    status: Literal["submitted", "approved", "rejected", "cancelled"]
    submitted_by_name: str
    is_mine: bool
    can_decide: bool
    created_at: datetime
    decided_by_name: str | None
    decision_note: str | None
    items: list[AdjustmentItemOut]


class TransferLineIn(BaseModel):
    variant_id: UUID
    quantity: Quantity


class TransferIn(BaseModel):
    from_warehouse_id: UUID
    to_warehouse_id: UUID
    note: Line = ""
    lines: Annotated[list[TransferLineIn], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.from_warehouse_id == self.to_warehouse_id:
            raise ValueError("choose two different warehouses")
        if len({i.variant_id for i in self.lines}) != len(self.lines):
            raise ValueError("name each product once")
        return self


class TransferReceiptItem(BaseModel):
    item_id: UUID
    quantity: Quantity
    hold: bool = False  # Arrived, but damaged or to be checked


class TransferReceiveIn(BaseModel):
    items: Annotated[list[TransferReceiptItem], Field(min_length=1, max_length=200)]

    @model_validator(mode="after")
    def _once(self) -> Self:
        if len({(i.item_id, i.hold) for i in self.items}) != len(self.items):
            raise ValueError("name each line once")
        return self


class TransferLineOut(BaseModel):
    variant_id: UUID
    product: str
    base_unit_code: str
    quantity: Decimal


class TransferItemOut(BaseModel):
    id: UUID
    variant_id: UUID
    product: str
    base_unit_code: str
    batch_number: str
    sent: Decimal
    received: Decimal
    lost: Decimal
    open: Decimal


class TransferRow(BaseModel):
    id: UUID
    number: str
    status: Literal["requested", "in_transit", "received", "cancelled"]
    from_warehouse_id: UUID
    from_name: str
    to_warehouse_id: UUID
    to_name: str
    created_at: datetime
    sent_at: datetime | None


class TransferOut(TransferRow):
    note: str
    requested_by_name: str
    sent_by_name: str | None
    received_by_name: str | None
    loss_reason: str | None
    can_send: bool
    can_receive: bool
    can_write_off: bool
    lines: list[TransferLineOut]
    items: list[TransferItemOut]


class StocktakeIn(BaseModel):
    warehouse_id: UUID
    category_id: UUID | None = None
    note: Line = ""


class CountIn(BaseModel):
    line_id: UUID
    counted: Count


class CountsIn(BaseModel):
    counts: Annotated[list[CountIn], Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def _once(self) -> Self:
        if len({c.line_id for c in self.counts}) != len(self.counts):
            raise ValueError("name each line once")
        return self


class StocktakeLineIn(BaseModel):
    batch_id: UUID
    bin_id: UUID


class StocktakeLineOut(BaseModel):
    """`expected` and `difference` are null until the count is submitted, so that nobody copies the books."""

    id: UUID
    variant_id: UUID
    product: str
    sku: str
    base_unit_code: str
    batch_number: str
    lot: str | None
    bin_code: str
    counted: Decimal | None
    counted_by_name: str | None
    expected: Decimal | None
    difference: Decimal | None


class StocktakeRow(BaseModel):
    id: UUID
    number: str
    warehouse_id: UUID
    warehouse_name: str
    status: Literal["counting", "submitted", "approved", "cancelled"]
    created_by_name: str
    created_at: datetime
    lines: int
    counted: int


class StocktakeOut(StocktakeRow):
    note: str
    submitted_by_name: str | None
    decided_by_name: str | None
    decision_note: str | None
    can_decide: bool
    items: list[StocktakeLineOut]


class RuleIn(BaseModel):
    warehouse_id: UUID
    variant_id: UUID
    minimum: Quantity
    target: Quantity

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.target < self.minimum:
            raise ValueError("the target is below the minimum")
        return self


class RuleKey(BaseModel):
    warehouse_id: UUID
    variant_id: UUID


class ReorderOut(BaseModel):
    warehouse_id: UUID
    warehouse_name: str
    variant_id: UUID
    product: str
    base_unit_code: str
    minimum: Decimal
    target: Decimal
    available: Decimal
    is_low: bool
    shortfall: Decimal  # Up to the target. Does not take off what is already ordered
    on_order: Decimal | None  # Open orders of the whole organisation; null without the right to see orders
    in_transit: Decimal  # On the way to this warehouse from another one


class AgeBucket(BaseModel):
    variant_id: UUID
    product: str
    base_unit_code: str
    days_0_30: Decimal
    days_31_90: Decimal
    days_91_180: Decimal
    days_over_180: Decimal
    oldest: date


class ProblemOut(BaseModel):
    kind: str
    variant_id: UUID
    product: str
    detail: str


class ReconciliationOut(BaseModel):
    checked_products: int
    checked_places: int
    problems: list[ProblemOut]


class LookupOut(BaseModel):
    code: str
    matched: Literal["barcode", "sku", "batch"]
    variant_id: UUID
