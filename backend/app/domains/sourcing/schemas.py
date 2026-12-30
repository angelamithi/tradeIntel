from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, ClassVar, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.domains.catalogue.schemas import Code, Out
from app.domains.identity.schemas import Email
from app.domains.tenancy.schemas import Country, Currency, Name, PatchModel

Incoterm = Literal["EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP", "LOCAL"]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Price = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=4)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]
Extra = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=6)]


class SupplierIn(BaseModel):
    name: Name
    country_code: Country
    notes: Notes = ""


class SupplierPatch(PatchModel):
    CLEARABLE: ClassVar = frozenset[str]()

    name: Name | None = None
    country_code: Country | None = None
    notes: Notes | None = None
    is_active: bool | None = None


class SupplierOut(Out):
    id: UUID
    name: str
    country_code: str
    notes: str
    is_active: bool
    version: int
    created_at: datetime
    open_quotes: int


Person = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]


class SupplierContactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Person | None = None
    job_role: Person | None = None
    email: Email | None = None
    phone: Annotated[str, StringConstraints(pattern=r"^\+?[0-9 ()-]{6,24}$")] | None = None

    @model_validator(mode="after")
    def _reachable(self) -> Self:
        if not (self.name or self.job_role):
            raise ValueError("enter a name or a role")
        if not (self.email or self.phone):
            raise ValueError("enter an email address or a phone number")
        return self


class SupplierContactsPut(BaseModel):
    contacts: Annotated[list[SupplierContactIn], Field(max_length=3)]


class SupplierContactOut(Out):
    id: UUID
    name: str | None
    job_role: str | None
    email: str | None
    phone: str | None


class QuoteIn(BaseModel):
    supplier_id: UUID
    variant_id: UUID
    quoted_on: date
    valid_until: date | None = None
    currency: Currency
    unit_code: Code
    # Needed when the catalogue cannot tell how much the priced unit holds.
    units_per_pack: Quantity | None = None
    unit_price: Price
    minimum_order: Quantity
    incoterm: Incoterm
    named_place: Line = ""
    lead_time_days: Annotated[int, Field(ge=0, le=365)]
    payment_terms: Line = ""
    extra_cost_per_unit: Extra | None = None
    extra_cost_note: Line = ""
    meets_specification: bool | None = None

    @model_validator(mode="after")
    def _dates(self) -> Self:
        if self.valid_until and self.valid_until < self.quoted_on:
            raise ValueError("the offer cannot end before it was made")
        if self.incoterm != "LOCAL" and not self.named_place:
            raise ValueError("an Incoterm needs its named place")
        return self


class QuoteOut(BaseModel):
    """An offer with its cost worked out at today's exchange rate."""

    id: UUID
    supplier_id: UUID
    supplier_name: str
    supplier_country: str
    variant_id: UUID
    product: str
    base_unit_code: str
    quoted_on: date
    valid_until: date | None
    status: Literal["open", "expired", "withdrawn"]
    currency: str
    unit_code: str
    units_per_pack: Decimal
    unit_price: Decimal
    minimum_order: Decimal
    incoterm: str
    named_place: str
    lead_time_days: int
    payment_terms: str
    extra_cost_note: str
    meets_specification: bool | None
    base_currency: str
    exchange_rate: Decimal | None
    price_per_unit: Decimal | None  # Base currency, per base unit
    extra_cost_per_unit: Decimal | None
    landed_cost_per_unit: Decimal | None  # Estimate. Null when a part of it is unknown
    minimum_order_units: Decimal
    minimum_order_cost: Decimal | None
    missing: list[str]


class ComparedQuote(QuoteOut):
    # Another product with the same required attributes, not the one asked about.
    is_equivalent_product: bool
    difference_percent: Decimal | None  # From the cheapest comparable offer


class QuoteComparison(BaseModel):
    variant_id: UUID
    product: str
    base_unit_code: str
    base_currency: str
    calculated_at: datetime
    matched_on: list[str]  # Attributes used to find equivalent products
    quotes: list[ComparedQuote]
