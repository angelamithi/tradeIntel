"""Transactional outbox (ADR-0008). Payloads carry identifiers only."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func, insert, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.context import correlation_id
from app.core.db import Base, UuidPk


class OutboxEvent(UuidPk, Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'processing', 'done', 'dead')", name="status"),
        Index(
            "ix_outbox_events_due",
            "available_at",
            postgresql_where=text("status IN ('pending', 'processing')"),
        ),
    )

    # Null only for identity events, which have no tenant.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("tenants.id"))
    event_type: Mapped[str]
    payload: Mapped[dict[str, str]] = mapped_column(JSONB)
    correlation_id: Mapped[str] = mapped_column(server_default="")
    status: Mapped[str] = mapped_column(server_default="pending")
    attempts: Mapped[int] = mapped_column(server_default="0")
    last_error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def publish(db: Session, event_type: str, tenant_id: UUID | None, **payload: UUID | str) -> None:
    db.execute(
        insert(OutboxEvent).values(
            tenant_id=tenant_id,
            event_type=event_type,
            payload={k: str(v) for k, v in payload.items()},
            correlation_id=correlation_id.get(),
        )
    )
