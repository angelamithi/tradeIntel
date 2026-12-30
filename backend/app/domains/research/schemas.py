from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, field_validator, model_validator

from app.domains.catalogue.schemas import Code
from app.domains.customers.schemas import CustomerBase, Note, Short
from app.domains.tenancy.schemas import Currency

SCHEMA_VERSION = 1
MAX_AGE = timedelta(days=60)

Price = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=4)]
Quantity = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=6)]
PackSize = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]
Score = Annotated[int, Field(ge=1, le=5)]
ProductText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)]
Frequency = Literal["daily", "weekly", "fortnightly", "monthly", "quarterly", "rarely"]
PaymentTerms = Literal["cash", "on_delivery", "days_7", "days_14", "days_30", "days_60", "other"]


class ObservationIn(BaseModel):
    category_id: UUID
    variant_id: UUID | None = None
    product_text: ProductText | None = None
    brand_text: Short | None = None
    supplier_text: Short | None = None
    currency: Currency
    tax_basis: Literal["included", "excluded", "unknown"]
    price_level: Literal["retail", "wholesale"]
    unit_code: Code
    # Needed when the catalogue cannot tell how much the priced unit holds.
    units_per_pack: PackSize | None = None
    base_unit_code: Code | None = None
    buying_price: Price | None = None
    selling_price: Price | None = None
    target_price: Price | None = None
    monthly_demand: Quantity | None = None
    purchase_frequency: Frequency | None = None
    payment_terms: PaymentTerms | None = None
    quality: Score | None = None
    pain_points: Note = ""
    willingness: Score | None = None
    commitment: Literal["none", "verbal", "written", "deposit"] = "none"
    commitment_note: Short | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.variant_id is None) == (self.product_text is None):
            raise ValueError("choose a catalogue product or describe one")
        if self.product_text and not self.base_unit_code:
            raise ValueError("a described product needs its base unit")
        if self.buying_price is None and self.selling_price is None and self.target_price is None:
            raise ValueError("enter at least one price")
        return self


class NewCustomer(CustomerBase):
    """A customer met in the field. The device chooses the ID, as for the survey."""

    id: UUID


class FollowUpRequest(BaseModel):
    due_on: date
    note: Note = ""


class SurveySubmit(BaseModel):
    id: UUID
    # Who and where the draft was made. Both must match the session, so that a draft kept on a device can
    # never be sent into another organisation or under another name.
    tenant_id: UUID
    user_id: UUID
    schema_version: Literal[1]
    revision: Annotated[int, Field(ge=1, le=100)]
    source: Literal["web", "native"]
    customer_id: UUID | None = None
    new_customer: NewCustomer | None = None
    visited_at: AwareDatetime
    notes: Note = ""
    observations: Annotated[list[ObservationIn], Field(min_length=1, max_length=30)]
    follow_up: FollowUpRequest | None = None

    @field_validator("visited_at")
    @classmethod
    def _recent(cls, v: datetime) -> datetime:
        now = datetime.now(v.tzinfo)
        if v > now + timedelta(hours=1):
            raise ValueError("the visit cannot be in the future")
        if v < now - MAX_AGE:
            raise ValueError("the visit is more than 60 days ago")
        return v

    @model_validator(mode="after")
    def _one_customer(self) -> Self:
        if (self.customer_id is None) == (self.new_customer is None):
            raise ValueError("choose a customer or add a new one")
        return self


class ObservationOut(BaseModel):
    id: UUID
    category_id: UUID
    category_name: str
    variant_id: UUID | None
    product: str
    brand_text: str | None
    supplier_text: str | None
    currency: str
    tax_basis: str
    price_level: str
    unit_code: str
    units_per_pack: Decimal
    base_unit_code: str
    buying_price: Decimal | None
    selling_price: Decimal | None
    target_price: Decimal | None
    base_currency: str
    exchange_rate: Decimal | None
    normal_buying_price: Decimal | None
    normal_selling_price: Decimal | None
    normal_target_price: Decimal | None
    monthly_demand: Decimal | None
    purchase_frequency: str | None
    payment_terms: str | None
    quality: int | None
    pain_points: str
    willingness: int | None
    commitment: str
    commitment_note: str | None


class PhotoOut(BaseModel):
    id: UUID
    width: int
    height: int
    byte_size: int
    created_at: datetime


class ReviewEventOut(BaseModel):
    revision: int
    from_status: str | None
    to_status: str
    actor_name: str | None
    reason: str | None
    created_at: datetime


class SurveyOut(BaseModel):
    id: UUID
    customer_id: UUID
    customer_name: str
    town: str
    marketer_name: str
    is_mine: bool
    status: str
    revision: int
    flags: list[str]
    visited_at: datetime
    submitted_at: datetime
    created_at: datetime
    rejection_reason: str | None
    product_count: int


class SurveyDetail(SurveyOut):
    notes: str
    observations: list[ObservationOut]
    photos: list[PhotoOut]
    history: list[ReviewEventOut]


class SubmitOut(BaseModel):
    id: UUID
    status: str
    revision: int
    flags: list[str]
    customer_id: UUID
    # False when this submission had already been received.
    accepted_now: bool


class ApproveIn(BaseModel):
    # The revision that was on screen, so that nobody approves a correction they have not seen.
    revision: Annotated[int, Field(ge=1)]


class RejectIn(ApproveIn):
    reason: Reason


class PriceRow(BaseModel):
    observation: ObservationOut
    survey_id: UUID
    town: str
    visited_at: datetime


class PriceSummary(BaseModel):
    """Approved buying prices of one product, per base unit, in the base currency.

    Retail and wholesale, and prices with and without tax, are never mixed.
    """

    price_level: str
    tax_basis: str
    base_unit_code: str
    currency: str
    observations: int
    businesses: int
    with_price: int
    lowest: Decimal | None
    median: Decimal | None
    highest: Decimal | None
    latest_visit: datetime


class MarketerActivity(BaseModel):
    membership_id: UUID
    name: str
    submitted: int
    approved: int
    rejected: int
    flagged: int
    open_follow_ups: int
    overdue_follow_ups: int
    last_submission_at: datetime | None


class FieldCustomer(BaseModel):
    id: UUID
    name: str
    town: str
    area: str


class FieldVariant(BaseModel):
    id: UUID
    category_id: UUID
    label: str
    base_unit_code: str
    units: list[str]


class FieldCategory(BaseModel):
    id: UUID
    name: str


class FieldUnit(BaseModel):
    code: str
    name: str


class FieldNotice(BaseModel):
    language: Literal["en", "sw"]
    text: str


class FieldData(BaseModel):
    """What a device needs to record surveys without a connection. No contacts and no locations."""

    generated_at: datetime
    base_currency: str
    customers: list[FieldCustomer]
    customers_truncated: bool
    categories: list[FieldCategory]
    variants: list[FieldVariant]
    variants_truncated: bool
    units: list[FieldUnit]
    notices: list[FieldNotice] = []  # What to tell people before their details are written down
