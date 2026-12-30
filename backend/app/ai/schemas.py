from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.ai.answer import Result

AgentName = Literal[
    "market_intelligence",
    "supplier_comparison",
    "business_assistant",
    "import_planning",
    "inventory_planning",
    "sales_assistant",
    "finance_assistant",
]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


class AiSettingsIn(BaseModel):
    version: Annotated[int, Field(ge=0)]
    enabled: bool
    share_remarks: bool
    monthly_token_limit: Annotated[int, Field(ge=0, le=100_000_000)]
    # Confirms the notice about what is sent where. Needed to turn the assistant on.
    acknowledged: bool = False

    @model_validator(mode="after")
    def _notice(self) -> Self:
        if self.enabled and not self.acknowledged:
            raise ValueError("confirm the notice before turning the assistant on")
        return self


class AiSettingsOut(BaseModel):
    version: int
    enabled: bool
    share_remarks: bool
    monthly_token_limit: int
    acknowledged_at: datetime | None
    ceiling: int


class AiStatus(BaseModel):
    available: bool
    reason: Literal["switched_off", "not_configured", "not_enabled", "limit_reached"] | None
    provider: str
    model: str
    is_sandbox: bool
    agents: list[str]
    tokens_used: int
    monthly_token_limit: int


class AskIn(BaseModel):
    agent: AgentName
    question: Question


class TraceStep(BaseModel):
    tool: str
    outcome: str


class AiRequestOut(BaseModel):
    id: UUID
    agent: str
    question: str
    status: Literal["queued", "running", "done", "failed"]
    failure: str | None
    provider: str
    model: str
    prompt_version: int
    result: Result | None
    trace: list[TraceStep]
    tokens: int
    created_at: datetime
    finished_at: datetime | None
