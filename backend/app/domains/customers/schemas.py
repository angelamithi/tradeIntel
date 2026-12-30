from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, ClassVar, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.domains.tenancy.schemas import Name, PatchModel

BusinessType = Literal[
    "retailer", "wholesaler", "supermarket", "hardware_store", "workshop", "contractor", "institution",
    "distributor", "other",
]  # fmt: skip
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, min_length=7, max_length=20)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class ContactIn(BaseModel):
    """Name or role, and a phone number. Nothing else is accepted, so nothing else can be collected."""

    model_config = {"extra": "forbid"}

    name: Short | None = None
    job_role: Short | None = None
    phone: Phone | None = None
    notice_given: Annotated[bool, Field(description="The person was told who keeps this and why")]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not (self.name or self.phone):
            raise ValueError("a name or a phone number is required")
        if not self.notice_given:
            raise ValueError("tell the person who keeps their details and why, then confirm it")
        return self


class ContactOut(BaseModel):
    id: UUID
    name: str | None
    job_role: str | None
    phone: str | None
    notice_given_at: datetime


class LocationIn(BaseModel):
    latitude: Annotated[Decimal, Field(ge=-90, le=90)]
    longitude: Annotated[Decimal, Field(ge=-180, le=180)]
    agreed: Annotated[bool, Field(description="The business agreed that its location is stored")]

    @model_validator(mode="after")
    def _agreed(self) -> Self:
        if not self.agreed:
            raise ValueError("a location can only be stored if the business agreed")
        return self


class CustomerBase(BaseModel):
    name: Name
    business_type: BusinessType
    town: Name
    area: Short = ""
    landmark: Short = ""
    branch_id: UUID | None = None
    location: LocationIn | None = None
    contacts: Annotated[list[ContactIn], Field(max_length=3)] = []


class CustomerIn(CustomerBase):
    confirm_similar: Annotated[bool, Field(description="Create it although a similar one exists")] = False


class CustomerPatch(PatchModel):
    CLEARABLE: ClassVar = frozenset({"location", "branch_id"})

    name: Name | None = None
    business_type: BusinessType | None = None
    town: Name | None = None
    area: Short | None = None
    landmark: Short | None = None
    branch_id: UUID | None = None
    location: LocationIn | None = None
    status: Literal["prospect", "active", "archived"] | None = None


class ContactsPut(BaseModel):
    contacts: Annotated[list[ContactIn], Field(max_length=3)]


class CustomerOut(BaseModel):
    id: UUID
    name: str
    business_type: str
    town: str
    area: str
    landmark: str
    branch_id: UUID | None
    status: str
    latitude: Decimal | None
    longitude: Decimal | None
    location_is_approximate: bool
    last_activity_at: datetime
    created_at: datetime
    version: int
    # Null when the caller may see the business but not the people in it.
    contacts: list[ContactOut] | None


class MergeIn(BaseModel):
    into_id: UUID


class SimilarCustomer(BaseModel):
    id: UUID
    name: str
    town: str


class CustomerAssignmentIn(BaseModel):
    membership_id: UUID
    customer_id: UUID | None = None
    town: Name | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.customer_id is None) == (self.town is None):
            raise ValueError("choose either a customer or a town")
        return self


class CustomerAssignmentOut(BaseModel):
    id: UUID
    membership_id: UUID
    member_name: str
    customer_id: UUID | None
    customer_name: str | None
    town: str | None
    ended_at: datetime | None
    created_at: datetime


class FollowUpOut(BaseModel):
    id: UUID
    customer_id: UUID
    customer_name: str
    member_name: str
    due_on: date
    note: str
    done_at: datetime | None
    outcome: str | None


class FollowUpIn(BaseModel):
    customer_id: UUID
    due_on: date
    note: Note = ""


class FollowUpDone(BaseModel):
    outcome: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=500)]
