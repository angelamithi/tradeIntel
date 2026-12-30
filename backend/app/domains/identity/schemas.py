import re
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
)

# Short, obvious choices. A breached-password check needs an external service and is not implemented.
_COMMON = ("password", "qwerty", "123456", "letmein", "welcome", "tradeintel", "administrator")


def _password_strength(value: str) -> str:
    reduced = re.sub(r"[^a-z0-9]", "", value.lower().replace("0", "o").replace("@", "a").replace("$", "s"))
    stripped = reduced
    for word in _COMMON:
        stripped = stripped.replace(word.replace("0", "o"), "")
    if len(set(value)) < 5 or len(stripped) < 6:
        raise ValueError("Choose a less predictable password")
    return value


Email = Annotated[EmailStr, BeforeValidator(lambda v: v.strip().lower() if isinstance(v, str) else v)]
Password = Annotated[str, Field(max_length=128)]
NewPassword = Annotated[str, Field(min_length=12, max_length=128), AfterValidator(_password_strength)]
Token = Annotated[str, Field(min_length=20, max_length=200)]
FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]


class LoginIn(BaseModel):
    email: Email
    password: Password


class TokensOut(BaseModel):
    """Returned to native clients only. Browsers receive HttpOnly cookies."""

    access_token: str
    refresh_token: str
    expires_in: int


class LoginOut(BaseModel):
    # join: a temporary password. It is the token for /auth/invitations/inspect and /accept.
    status: Literal["authenticated", "mfa_required", "join"]
    mfa_token: str | None = None
    tokens: TokensOut | None = None


class MfaVerifyIn(BaseModel):
    mfa_token: Token
    code: Annotated[str, Field(min_length=6, max_length=20)]


class RefreshIn(BaseModel):
    refresh_token: Token | None = None


class RefreshOut(BaseModel):
    tokens: TokensOut | None = None


class SwitchTenantIn(BaseModel):
    tenant_id: UUID


class MembershipSummary(BaseModel):
    tenant_id: UUID
    tenant_name: str
    tenant_status: str


class UserOut(BaseModel):
    id: UUID
    email: str
    full_name: str
    mfa_enabled: bool


class AnnouncementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    severity: Literal["info", "warning", "incident"]
    message: str
    starts_at: datetime
    ends_at: datetime | None


class ActiveTenant(BaseModel):
    id: UUID
    name: str
    base_currency: str
    timezone: str
    roles: list[str]
    permissions: list[str]
    branch_permissions: dict[UUID, list[str]]
    is_support: bool = False  # Looking with leave of the organisation. Nothing can be changed


class MeOut(BaseModel):
    user: UserOut
    memberships: list[MembershipSummary]
    support_tenants: list[MembershipSummary] = []
    can_leave: bool = False  # The organisation is not active, but this person may take its records
    announcements: list[AnnouncementOut] = []
    active_tenant: ActiveTenant | None
    # Why the session has no usable tenant: no_active_tenant, not_a_member, tenant_suspended, mfa_required...
    tenant_blocked: str | None
    is_platform_admin: bool
    mfa_verified: bool
    csrf_token: str


class EmailIn(BaseModel):
    email: Email


class PasswordResetIn(BaseModel):
    token: Token
    password: NewPassword


class PasswordChangeIn(BaseModel):
    current_password: Password
    new_password: NewPassword


class PasswordConfirmIn(BaseModel):
    password: Password


class MfaEnrolOut(BaseModel):
    secret: str
    otpauth_uri: str


class MfaConfirmIn(BaseModel):
    code: Annotated[str, Field(pattern=r"^\d{6}$")]


class MfaConfirmOut(BaseModel):
    recovery_codes: list[str]
    tokens: TokensOut | None = None


class SessionOut(BaseModel):
    id: UUID
    current: bool
    client_type: str
    user_agent: str
    ip_address: str
    created_at: datetime
    last_seen_at: datetime


class InvitationTokenIn(BaseModel):
    token: Token


class InvitationInspectOut(BaseModel):
    tenant_name: str
    email: str
    roles: list[str]
    account_exists: bool


class InvitationAcceptIn(BaseModel):
    token: Token
    full_name: FullName | None = None
    password: NewPassword | None = None
