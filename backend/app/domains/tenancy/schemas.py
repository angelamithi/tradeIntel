from datetime import datetime
from typing import Annotated, ClassVar
from uuid import UUID
from zoneinfo import available_timezones

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.domains.identity.schemas import Email
from app.domains.inventory.valuation import CostingMethod


def _timezone(value: str) -> str:
    if value not in available_timezones():
        raise ValueError("Unknown time zone")
    return value


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Country = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
TimeZone = Annotated[str, AfterValidator(_timezone)]
Version = Annotated[int, Field(ge=1)]


class PatchModel(BaseModel):
    """Omitted fields stay unchanged. Null is refused unless the subclass lists the field as clearable."""

    version: Version

    @model_validator(mode="after")
    def _no_nulls(self) -> "PatchModel":
        clearable: frozenset[str] = getattr(type(self), "CLEARABLE", frozenset())
        for name in self.model_fields_set:
            if getattr(self, name) is None and name not in clearable:
                raise ValueError(f"{name} cannot be null")
        return self


class TenantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str
    name: str
    contact_email: str
    status: str
    country_code: str
    base_currency: str
    timezone: str
    stock_costing: CostingMethod
    version: int
    created_at: datetime


class TenantPatch(PatchModel):
    name: Name | None = None
    contact_email: Email | None = None
    country_code: Country | None = None
    base_currency: Currency | None = None
    timezone: TimeZone | None = None
    stock_costing: CostingMethod | None = None


class SubscriptionOut(BaseModel):
    plan_code: str
    seat_limit: int
    seats_used: int
    storage_mb: int
    storage_used_bytes: int
    ai_monthly_tokens: int
    ai_tokens_used: int
    modules_off: list[str]
    trial_ends_at: datetime | None
    plan_name: str
    charges_overdue: int


class BranchIn(BaseModel):
    code: Annotated[
        str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9-]{2,12}$")
    ]
    name: Name
    town: Name | None = None


class BranchPatch(PatchModel):
    CLEARABLE: ClassVar = frozenset({"town"})

    name: Name | None = None
    town: Name | None = None
    is_active: bool | None = None


class BranchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    town: str | None
    is_active: bool
    version: int
    created_at: datetime
