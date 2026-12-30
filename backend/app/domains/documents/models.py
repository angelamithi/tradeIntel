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
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, UuidPk

KINDS = (
    "quotation", "proforma", "invoice", "packing_list", "transport_document", "customs_entry", "certificate",
    "insurance", "payment_proof", "photo", "other",
)  # fmt: skip
MAX_BYTES = 5 * 1024 * 1024


class Document(UuidPk, Base):
    """A file on a supplier, product, order, shipment or sample. It cannot be opened before it was checked."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(supplier_id, variant_id, order_id, shipment_id, sample_id, delivery_id, expense_id) = 1",
            name="one_owner",
        ),
        CheckConstraint("kind IN ('" + "', '".join(KINDS) + "')", name="kind"),
        CheckConstraint("status IN ('checking', 'clean', 'unscanned', 'blocked')", name="status"),
        CheckConstraint("media_type IN ('application/pdf', 'image/jpeg')", name="media_type"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "supplier_id"], ["suppliers.tenant_id", "suppliers.id"]),
        ForeignKeyConstraint(["tenant_id", "variant_id"], ["variants.tenant_id", "variants.id"]),
        ForeignKeyConstraint(["tenant_id", "order_id"], ["purchase_orders.tenant_id", "purchase_orders.id"]),
        ForeignKeyConstraint(["tenant_id", "shipment_id"], ["shipments.tenant_id", "shipments.id"]),
        ForeignKeyConstraint(["tenant_id", "sample_id"], ["samples.tenant_id", "samples.id"]),
        ForeignKeyConstraint(["tenant_id", "delivery_id"], ["deliveries.tenant_id", "deliveries.id"]),
        ForeignKeyConstraint(["tenant_id", "expense_id"], ["expenses.tenant_id", "expenses.id"]),
        Index("ix_documents_expense", "tenant_id", "expense_id"),
        Index("ix_documents_supplier", "tenant_id", "supplier_id"),
        Index("ix_documents_variant", "tenant_id", "variant_id"),
        Index("ix_documents_order", "tenant_id", "order_id"),
        Index("ix_documents_shipment", "tenant_id", "shipment_id"),
        Index("ix_documents_sample", "tenant_id", "sample_id"),
        Index("ix_documents_delivery", "tenant_id", "delivery_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    supplier_id: Mapped[UUID | None]
    variant_id: Mapped[UUID | None]
    order_id: Mapped[UUID | None]
    shipment_id: Mapped[UUID | None]
    sample_id: Mapped[UUID | None]
    delivery_id: Mapped[UUID | None]
    expense_id: Mapped[UUID | None]
    kind: Mapped[str]
    title: Mapped[str]
    media_type: Mapped[str]
    byte_size: Mapped[int]
    source_sha256: Mapped[str]
    status: Mapped[str]
    finding: Mapped[str | None]  # Why it was blocked
    uploaded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocumentBlob(Base):
    __tablename__ = "document_blobs"
    __table_args__ = (
        CheckConstraint(f"octet_length(content) <= {MAX_BYTES}", name="content_size"),
        ForeignKeyConstraint(
            ["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"], ondelete="CASCADE"
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    document_id: Mapped[UUID] = mapped_column(primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)
