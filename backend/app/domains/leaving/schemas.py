from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.domains.access.schemas import Reason
from app.domains.identity.schemas import Password
from app.domains.platform.schemas import ClosureOut


class ExportIn(BaseModel):
    with_files: bool = True
    password: Password


class ExportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    with_files: bool
    status: Literal["queued", "running", "ready", "failed", "removed"]
    problem: str | None
    tables: int | None
    rows: int | None
    byte_size: int | None
    sha256: str | None
    created_at: datetime
    finished_at: datetime | None
    expires_at: datetime | None


class ClosingIn(BaseModel):
    name: str  # Typed again, so that nobody closes the wrong one
    reason: Reason
    password: Password


class LeavingOut(BaseModel):
    """Also for people whose organisation is suspended or closed."""

    name: str
    status: str
    can_export: bool
    can_close: bool
    closure: ClosureOut | None
    closing_days: int
    erasing_days: int
