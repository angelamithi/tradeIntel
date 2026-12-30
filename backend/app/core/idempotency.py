"""Idempotency keys for tenant mutations.

The key row is inserted in the business transaction. A concurrent duplicate blocks on the primary key until
the first request commits, then replays its response. If the first rolls back, the duplicate runs normally.
"""

import json
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Header, Response
from pydantic import BaseModel
from sqlalchemy import DateTime, ForeignKey, func, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.db import Base
from app.core.errors import Unprocessable
from app.security.crypto import sha256


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    request_hash: Mapped[str]
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


IdempotencyKey = Annotated[
    str | None, Header(alias="Idempotency-Key", min_length=8, max_length=100, pattern=r"^[\w.:-]+$")
]

# Required where a repeated request would record money or goods twice.
RequiredIdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=8, max_length=100, pattern=r"^[\w.:-]+$")
]


def _canonical(value: object) -> object:
    return sorted(map(str, value)) if isinstance(value, set | frozenset) else str(value)


def run[M: BaseModel](
    db: Session,
    response: Response,
    *,
    key: str | None,
    tenant_id: UUID,
    user_id: UUID,
    operation: str,
    body: BaseModel,
    model: type[M],
    action: Callable[[], M],
) -> M:
    if key is None:
        return action()
    request_hash = sha256(
        operation + "\n" + json.dumps(body.model_dump(), sort_keys=True, default=_canonical)
    )
    where = (
        IdempotencyRecord.tenant_id == tenant_id,
        IdempotencyRecord.user_id == user_id,
        IdempotencyRecord.key == key,
    )
    claimed = db.execute(
        insert(IdempotencyRecord)
        .values(tenant_id=tenant_id, user_id=user_id, key=key, request_hash=request_hash)
        .on_conflict_do_nothing()
        .returning(IdempotencyRecord.key)
    ).scalar()
    if claimed is None:
        record = db.execute(select(IdempotencyRecord).where(*where)).scalar_one()
        if record.request_hash != request_hash:
            raise Unprocessable(
                "This idempotency key was already used for a different request", code="idempotency_key_reused"
            )
        response.headers["Idempotency-Replayed"] = "true"
        return model.model_validate(record.response)
    result = action()
    db.execute(update(IdempotencyRecord).where(*where).values(response=result.model_dump(mode="json")))
    return result
