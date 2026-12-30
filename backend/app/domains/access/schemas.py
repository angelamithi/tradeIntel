from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.domains.identity.schemas import Email

RoleName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class PermissionOut(BaseModel):
    code: str
    description: str
    privileged: bool
    branch_scopable: bool


class RoleOut(BaseModel):
    id: UUID
    name: str
    description: str
    is_system: bool
    permissions: list[str]
    member_count: int
    version: int


class RoleIn(BaseModel):
    name: RoleName
    description: Description = ""
    permissions: Annotated[set[str], Field(max_length=200)]


class RolePut(RoleIn):
    version: Annotated[int, Field(ge=1)]


class RoleAssignment(BaseModel):
    role_id: UUID
    scope_type: Literal["tenant", "branch"] = "tenant"
    branch_id: UUID | None = None

    @model_validator(mode="after")
    def _shape(self) -> "RoleAssignment":
        if (self.scope_type == "branch") != (self.branch_id is not None):
            raise ValueError("branch_id is required for a branch scope and not allowed otherwise")
        return self


Assignments = Annotated[list[RoleAssignment], Field(min_length=1, max_length=20)]


class AssignmentOut(BaseModel):
    role_id: UUID
    role_name: str
    scope_type: str
    branch_id: UUID | None
    branch_name: str | None


class MemberOut(BaseModel):
    id: UUID
    user_id: UUID
    email: str
    full_name: str
    mfa_enabled: bool
    status: str
    roles: list[AssignmentOut]
    created_at: datetime


class MemberRolesIn(BaseModel):
    roles: Assignments


class ReasonIn(BaseModel):
    reason: Reason


class InvitationIn(BaseModel):
    email: Email
    roles: Assignments


class InvitationOut(BaseModel):
    by_hand: bool
    id: UUID
    email: str
    status: Literal["pending", "accepted", "revoked", "expired"]
    roles: list[AssignmentOut]
    sent_at: datetime | None
    expires_at: datetime
    created_at: datetime


class TemporaryPasswordOut(BaseModel):
    """The only time that the temporary password is shown. It is not stored."""

    invitation: InvitationOut
    temporary_password: str
