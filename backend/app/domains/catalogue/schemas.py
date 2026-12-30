from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.domains.tenancy.schemas import Currency, Name, PatchModel, Version

Code = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
Sku = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9._/-]{2,40}$")
]
BarcodeText = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9-]{4,48}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
HsCode = Annotated[str, StringConstraints(pattern=r"^[0-9]{4,12}$")]
Factor = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UnitOut(Out):
    code: str
    name: str
    dimension: str
    factor: Decimal | None


class AttributeIn(BaseModel):
    code: Code
    label: Label
    data_type: Literal["text", "number", "boolean", "choice"]
    unit_label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None
    choices: Annotated[list[Label], Field(max_length=50)] = []
    required: bool = False

    @model_validator(mode="after")
    def _choices(self) -> Self:
        if (self.data_type == "choice") != bool(self.choices):
            raise ValueError("choices are required for the type 'choice' and not allowed otherwise")
        return self


class AttributesPut(BaseModel):
    version: Version
    attributes: Annotated[list[AttributeIn], Field(max_length=30)]

    @model_validator(mode="after")
    def _unique(self) -> Self:
        if len({a.code for a in self.attributes}) != len(self.attributes):
            raise ValueError("attribute codes must be unique")
        return self


class AttributeOut(Out):
    code: str
    label: str
    data_type: str
    unit_label: str | None
    choices: list[str]
    required: bool


class CategoryIn(BaseModel):
    name: Name


class CategoryPatch(PatchModel):
    name: Name | None = None
    is_active: bool | None = None


class CategoryOut(BaseModel):
    id: UUID
    name: str
    is_active: bool
    version: int
    attributes: list[AttributeOut]


class BrandIn(BaseModel):
    name: Name


class BrandOut(Out):
    id: UUID
    name: str


class ProductIn(BaseModel):
    category_id: UUID
    name: Name
    description: Text = ""


class ProductPatch(PatchModel):
    name: Name | None = None
    description: Text | None = None
    is_active: bool | None = None


class PackIn(BaseModel):
    unit_code: Code
    factor: Factor


class VariantIn(BaseModel):
    name: Name
    sku: Sku
    brand_id: UUID | None = None
    base_unit_code: Code
    hs_code: HsCode | None = None
    attributes: dict[str, Any] = {}
    barcodes: Annotated[set[BarcodeText], Field(max_length=20)] = set()
    packs: Annotated[list[PackIn], Field(max_length=10)] = []

    @model_validator(mode="after")
    def _packs(self) -> Self:
        codes = [p.unit_code for p in self.packs]
        if len(set(codes)) != len(codes) or self.base_unit_code in codes:
            raise ValueError("each pack unit may appear once and must differ from the base unit")
        return self


class VariantPut(VariantIn):
    version: Version
    is_active: bool = True


class VariantOut(BaseModel):
    id: UUID
    product_id: UUID
    product_name: str
    category_id: UUID
    name: str
    sku: str
    brand_id: UUID | None
    brand_name: str | None
    base_unit_code: str
    hs_code: str | None
    attributes: dict[str, Any]
    barcodes: list[str]
    packs: list[PackIn]
    is_active: bool
    version: int


class ProductOut(BaseModel):
    id: UUID
    category_id: UUID
    category_name: str
    name: str
    description: str
    is_active: bool
    version: int
    variant_count: int
    created_at: datetime


class RateIn(BaseModel):
    currency: Currency
    rate: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=8)]
    effective_on: date
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]


class RateOut(Out):
    id: UUID
    currency: str
    base_currency: str
    rate: Decimal
    effective_on: date
    source: str
