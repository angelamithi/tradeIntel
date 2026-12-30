from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, UuidPk


class _AuditColumns(UuidPk):
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor_user_id: Mapped[UUID | None]
    action: Mapped[str]
    outcome: Mapped[str]
    target_type: Mapped[str | None]
    target_id: Mapped[str | None]
    reason: Mapped[str | None]
    correlation_id: Mapped[str] = mapped_column(server_default="", default="")
    ip_address: Mapped[str] = mapped_column(server_default="", default="")
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}", default=dict)


class AuditEvent(_AuditColumns, Base):
    """Tenant audit trail. Append-only, enforced by grants and a trigger."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("actor_type IN ('user', 'platform', 'system')", name="actor_type"),
        CheckConstraint("outcome IN ('success', 'denied', 'failure')", name="outcome"),
        Index("ix_audit_events_tenant_id_created_at_id", "tenant_id", "created_at", "id"),
        Index("ix_audit_events_tenant_id_action", "tenant_id", "action"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    actor_type: Mapped[str]


class PlatformAuditEvent(_AuditColumns, Base):
    __tablename__ = "platform_audit_events"
    __table_args__ = (Index("ix_platform_audit_events_created_at_id", "created_at", "id"),)


class IdentityAuditEvent(_AuditColumns, Base):
    """Sign-in and credential events. They belong to a person, not to a tenant."""

    __tablename__ = "identity_audit_events"
    __table_args__ = (
        Index("ix_identity_audit_events_actor_user_id_created_at", "actor_user_id", "created_at"),
    )
