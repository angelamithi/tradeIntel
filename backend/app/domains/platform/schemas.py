from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.domains.access.schemas import Reason
from app.domains.identity.schemas import Email
from app.domains.tenancy.schemas import Country, Currency, Name, TimeZone, Version

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,48}[a-z0-9]$")]
PlanCode = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{1,30}$")]
Seats = Annotated[int, Field(ge=1, le=10_000)]
StorageMb = Annotated[int, Field(ge=0, le=10_000_000)]
Tokens = Annotated[int, Field(ge=0, le=1_000_000_000)]
Module = Literal["assistant", "connections", "finance", "sales"]
Area = Literal["people", "research", "purchasing", "stock", "sales", "finance"]
Price = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


class TenantCreate(BaseModel):
    name: Name
    slug: Slug
    owner_email: Email
    plan_code: PlanCode = "starter"
    seat_limit: Seats | None = None  # Null: as in the plan
    trial_days: Annotated[int, Field(ge=0, le=90)] = 14
    country_code: Country = "KE"
    base_currency: Currency = "KES"
    timezone: TimeZone = "Africa/Nairobi"


class SwitchIn(BaseModel):
    enabled: bool
    reason: Reason


class SwitchOut(BaseModel):
    name: str
    enabled: bool
    reason: str
    changed_at: datetime


class RenewOwnerIn(BaseModel):
    owner_email: Email


class SubscriptionPatch(BaseModel):
    version: Version
    plan_code: PlanCode
    seat_limit: Seats
    storage_mb: StorageMb
    ai_monthly_tokens: Tokens
    modules_off: list[Module] = []


class PlatformTenantOut(BaseModel):
    id: UUID
    slug: str
    name: str
    contact_email: str
    status: str
    status_reason: str | None
    country_code: str
    base_currency: str
    plan_code: str
    seat_limit: int
    seats_used: int
    storage_mb: int
    storage_used_bytes: int
    ai_monthly_tokens: int
    ai_tokens_used: int
    modules_off: list[str]
    closure_status: str | None
    trial_ends_at: datetime | None
    subscription_version: int
    created_at: datetime


class PlatformOverview(BaseModel):
    tenants_by_status: dict[str, int]
    active_members: int


class PlatformAuditOut(BaseModel):
    id: UUID
    created_at: datetime
    actor_email: str | None
    action: str
    outcome: str
    target_id: str | None
    reason: str | None
    correlation_id: str
    changes: dict[str, Any]


class _PlanBody(BaseModel):
    name: Name
    seat_limit: Seats
    storage_mb: StorageMb
    ai_monthly_tokens: Tokens
    modules_off: list[Module] = []
    monthly_price: Price | None = None  # Null: agreed with each customer
    currency: Currency | None = None

    @model_validator(mode="after")
    def _pair(self) -> Self:
        if (self.monthly_price is None) != (self.currency is None):
            raise ValueError("a price needs a currency, and a currency a price")
        self.modules_off = sorted(set(self.modules_off))
        return self


class PlanIn(_PlanBody):
    code: PlanCode


class PlanPut(_PlanBody):
    version: Version
    is_active: bool = True


class PlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    seat_limit: int
    storage_mb: int
    ai_monthly_tokens: int
    modules_off: list[str]
    monthly_price: Decimal | None
    currency: str | None
    is_active: bool
    version: int


class ChargeIn(BaseModel):
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
    period_from: date
    period_to: date
    amount: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
    currency: Currency
    due_on: date

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.period_to < self.period_from:
            raise ValueError("the period ends before it starts")
        return self


class PaidIn(BaseModel):
    paid_on: date
    reference: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""


class ChargeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    number: str
    description: str
    period_from: date
    period_to: date
    amount: Decimal
    currency: str
    due_on: date
    status: Literal["open", "paid", "cancelled"]
    paid_on: date | None
    reference: str
    created_at: datetime


class SupportIn(BaseModel):
    reason: Reason
    areas: Annotated[list[Area], Field(min_length=1, max_length=6)]
    hours: Annotated[int, Field(ge=1, le=72)] = 8


class SupportDecision(BaseModel):
    areas: Annotated[list[Area], Field(max_length=6)] | None = None  # Null: all that were asked for


class SupportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    user_name: str
    reason: str
    areas: list[Area]
    hours: int
    status: Literal["requested", "approved", "refused", "ended"]
    created_at: datetime
    decided_at: datetime | None
    expires_at: datetime | None
    ended_at: datetime | None
    is_active: bool = False
    is_mine: bool = False


class AnnouncementIn(BaseModel):
    severity: Literal["info", "warning", "incident"]
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)]
    ends_at: AwareDatetime | None = None


class CheckOut(BaseModel):
    name: str
    ok_at: datetime | None
    late: bool


class HealthOut(BaseModel):
    release: str
    tenants_by_status: dict[str, int]
    active_members: int
    file_bytes: int
    ai_tokens: int  # This month
    database_bytes: int
    redis_state: bool
    redis_cache: bool
    queue_waiting: int
    queue_dead: int
    queue_oldest: datetime | None  # Of those that are due
    checks: list[CheckOut]


class DeadEvent(BaseModel):
    id: UUID
    event_type: str
    attempts: int
    last_error: str | None  # The kind of error, never its text
    created_at: datetime


class ClosureOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: Literal["requested", "withdrawn", "closed", "erased"]
    reason: str
    requested_at: datetime
    closes_at: datetime
    erase_after: datetime
    hold_reason: str | None
    erased_at: datetime | None


class HoldIn(BaseModel):
    reason: Reason | None  # Null lifts it
