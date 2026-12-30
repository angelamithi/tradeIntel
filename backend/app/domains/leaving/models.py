"""Everything an organisation needs to take its records away and to leave."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, UuidPk

TZ = DateTime(timezone=True)


class TenantExport(UuidPk, Base):
    __tablename__ = "tenant_exports"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'ready', 'failed', 'removed')", name="status"),
        UniqueConstraint("tenant_id", "id"),
        Index("ix_tenant_exports_page", "tenant_id", "created_at", "id"),
        Index(
            "uq_tenant_exports_open", "tenant_id", unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )  # fmt: skip

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    with_files: Mapped[bool]
    status: Mapped[str] = mapped_column(server_default="queued", default="queued")
    problem: Mapped[str | None]
    tables: Mapped[int | None]
    rows: Mapped[int | None]
    byte_size: Mapped[int | None]
    sha256: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(TZ)
    finished_at: Mapped[datetime | None] = mapped_column(TZ)
    expires_at: Mapped[datetime | None] = mapped_column(TZ)


class ExportChunk(Base):
    """The archive in pieces, so that neither writing nor sending it needs all of it in memory."""

    __tablename__ = "export_chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "export_id"], ["tenant_exports.tenant_id", "tenant_exports.id"], ondelete="CASCADE"
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    export_id: Mapped[UUID] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)


class Closure(Base):
    """An organisation that wants to leave. One row per organisation, kept until everything is erased."""

    __tablename__ = "closures"
    __table_args__ = (
        CheckConstraint("status IN ('requested', 'withdrawn', 'closed', 'erased')", name="status"),
        CheckConstraint("erase_after >= closes_at", name="order"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    status: Mapped[str]
    reason: Mapped[str]
    requested_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    closes_at: Mapped[datetime] = mapped_column(TZ)
    erase_after: Mapped[datetime] = mapped_column(TZ)
    # For example a legal duty to keep records, or a dispute. Nothing is erased while it is set.
    hold_reason: Mapped[str | None]
    erased_at: Mapped[datetime | None] = mapped_column(TZ)
