"""Documents on suppliers, products, orders, shipments, samples and deliveries.

A picture is drawn again like a photo, so nothing of the original remains. A PDF is kept as it was sent: it stays
closed until the worker checked it, and it is only ever offered as a download.
"""

import hashlib
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import delete, func, select, true

from app.core.config import get_settings
from app.core.db import uow
from app.core.errors import Conflict, NotFound, PermissionDenied, Unprocessable
from app.core.outbox import publish
from app.domains.accounting import service as accounting
from app.domains.accounting.models import Expense
from app.domains.audit import service as audit
from app.domains.catalogue.models import Variant
from app.domains.documents.models import MAX_BYTES, Document, DocumentBlob
from app.domains.documents.schemas import DocumentIn, OwnerKind
from app.domains.imports import service as imports
from app.domains.imports.models import Shipment
from app.domains.purchasing.models import PurchaseOrder
from app.domains.quality.models import Sample
from app.domains.research import images
from app.domains.research.service import change_usage
from app.domains.sales import deliveries
from app.domains.sales.models import Delivery
from app.domains.sourcing.models import Supplier
from app.domains.tenancy.models import USABLE_STATUSES, Subscription, Tenant, UsageCounter
from app.integrations import scanner
from app.security.authz import TenantContext

log = structlog.get_logger(__name__)
PER_OWNER = 30


@dataclass(frozen=True)
class _Owner:
    model: Any
    column: Any
    read: tuple[str, ...]
    write: tuple[str, ...]


# Papers of an order or shipment show prices, so they need the right to see costs.
OWNERS: dict[OwnerKind, _Owner] = {
    "supplier": _Owner(Supplier, Document.supplier_id, ("supplier:read_cost",), ("supplier:manage",)),
    "product": _Owner(Variant, Document.variant_id, ("catalogue:read_all",), ("catalogue:manage",)),
    "order": _Owner(PurchaseOrder, Document.order_id, ("purchase:read_cost",), ("purchase:manage",)),
    "shipment": _Owner(Shipment, Document.shipment_id, ("purchase:read_cost",), ("shipment:manage",)),
    "sample": _Owner(
        Sample, Document.sample_id, ("supplier:read_cost", "quality:record"), ("quality:record",)
    ),
    # Proof of delivery. Who may see which one is decided per delivery, see `_check` and `_get`.
    "delivery": _Owner(
        Delivery, Document.delivery_id, ("delivery:manage", "sale:read"), ("delivery:manage",)
    ),
    # Bills. People see those of their own expenses.
    "expense": _Owner(
        Expense,
        Document.expense_id,
        ("expense:create", "expense:approve", "accounting:read"),
        ("expense:create",),
    ),
}
READ = tuple(dict.fromkeys(p for o in OWNERS.values() for p in o.read))
WRITE = tuple(dict.fromkeys(p for o in OWNERS.values() for p in o.write))


def _check(ctx: TenantContext, kind: OwnerKind, owner_id: UUID | None, *, write: bool) -> _Owner:
    owner = OWNERS[kind]
    needed = owner.write if write else owner.read
    if kind == "delivery":
        if not any(ctx.grants.has_somewhere(p) for p in needed):
            raise PermissionDenied(permission=needed[0])
        if owner_id is not None:
            deliveries.get_delivery(ctx, owner_id, manage=write)
        return owner
    if not any(ctx.grants.has(p) for p in needed):
        raise PermissionDenied(permission=needed[0])
    if owner_id is not None and kind == "expense":
        accounting.visible_expense(ctx, owner_id)
    elif owner_id is not None:
        found = select(owner.model.id).where(
            owner.model.tenant_id == ctx.tenant_id, owner.model.id == owner_id
        )
        if not ctx.db.execute(found).first():
            raise NotFound("Record not found", code="owner_not_found")
    return owner


def owner_of(row: Document) -> tuple[OwnerKind, UUID]:
    for kind, owner in OWNERS.items():
        if (id_ := getattr(row, owner.column.key)) is not None:
            return kind, id_
    raise AssertionError("one_owner constraint")


def list_documents(ctx: TenantContext, kind: OwnerKind, owner_id: UUID) -> list[Document]:
    owner = _check(ctx, kind, owner_id, write=False)
    return list(
        ctx.db.execute(
            select(Document)
            .where(Document.tenant_id == ctx.tenant_id, owner.column == owner_id)
            .order_by(Document.created_at.desc(), Document.id)
        ).scalars()
    )


def add_document(ctx: TenantContext, body: DocumentIn) -> UUID:
    owner = _check(ctx, body.owner, body.owner_id, write=True)
    # Two copies sent at once: the second waits, then sees the first.
    ctx.db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(str(body.id), 0))))
    raw = body.content
    digest = hashlib.sha256(raw).hexdigest()
    existing = ctx.db.execute(
        select(Document).where(Document.tenant_id == ctx.tenant_id, Document.id == body.id)
    ).scalar_one_or_none()
    if existing is not None:
        if existing.source_sha256 == digest and owner_of(existing) == (body.owner, body.owner_id):
            return existing.id
        raise Conflict("This ID was already used", code="document_conflict")
    if len(raw) > MAX_BYTES:
        raise Unprocessable("The file is larger than 5 MB", code="file_too_large")
    count = ctx.db.execute(
        select(func.count()).where(Document.tenant_id == ctx.tenant_id, owner.column == body.owner_id)
    ).scalar_one()
    if count >= PER_OWNER:
        raise Conflict(f"At most {PER_OWNER} files can be kept here", code="too_many_documents")
    # Decided by the content. What the sender calls the file does not matter.
    if raw.startswith(b"%PDF-"):
        if not scanner.configured() and get_settings().env in ("staging", "production"):
            raise Conflict(
                "PDF files cannot be accepted, because no malware scanner is set up", code="scanner_missing"
            )
        media_type, status = "application/pdf", "checking"
    elif raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[8:12] == b"WEBP":
        raw, media_type, status = images.clean(raw).content, "image/jpeg", "clean"
    else:
        raise Unprocessable("Send a PDF, JPEG, PNG or WebP file", code="unsupported_file")
    quota = ctx.db.execute(
        select(Subscription.photo_quota_mb).where(Subscription.tenant_id == ctx.tenant_id)
    ).scalar_one()
    if change_usage(ctx, len(raw)) > quota * 1024 * 1024:
        raise Conflict("The file storage of this plan is full", code="photo_quota_reached")
    ctx.db.add(
        Document(
            id=body.id, tenant_id=ctx.tenant_id, kind=body.kind, title=body.title, media_type=media_type,
            byte_size=len(raw), source_sha256=digest, status=status, uploaded_by=ctx.user_id,
            **{owner.column.key: body.owner_id},
        )
    )  # fmt: skip
    ctx.db.flush()
    ctx.db.add(DocumentBlob(tenant_id=ctx.tenant_id, document_id=body.id, content=raw))
    ctx.db.flush()
    if status == "checking":
        publish(ctx.db, "document.check", ctx.tenant_id, document_id=body.id)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "document.added", target=("document", body.id),
        changes={"owner": body.owner, "owner_id": str(body.owner_id), "kind": body.kind},
    )  # fmt: skip
    return body.id


def _get(ctx: TenantContext, document_id: UUID, *, write: bool) -> Document:
    row = ctx.db.execute(
        select(Document).where(Document.tenant_id == ctx.tenant_id, Document.id == document_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("File not found", code="document_not_found")
    kind, owner_id = owner_of(row)
    owner = OWNERS[kind]
    if kind == "delivery":
        try:
            deliveries.get_delivery(ctx, owner_id, manage=write)
        except (NotFound, PermissionDenied) as exc:
            raise NotFound("File not found", code="document_not_found") from exc
    elif not any(ctx.grants.has(p) for p in (owner.write if write else owner.read)):
        # Not even that it exists.
        raise NotFound("File not found", code="document_not_found")
    elif kind == "expense":
        try:
            accounting.visible_expense(ctx, owner_id)
        except NotFound as exc:
            raise NotFound("File not found", code="document_not_found") from exc
    return row


def read_document(ctx: TenantContext, document_id: UUID) -> tuple[Document, bytes]:
    row = _get(ctx, document_id, write=False)
    if row.status == "checking":
        raise Conflict("This file is still being checked", code="document_checking")
    if row.status == "blocked":
        raise Conflict("This file was blocked, because it may be harmful", code="document_blocked")
    content = ctx.db.execute(
        select(DocumentBlob.content).where(
            DocumentBlob.tenant_id == ctx.tenant_id, DocumentBlob.document_id == document_id
        )
    ).scalar_one()
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "document.opened", target=("document", document_id),
        changes={"kind": row.kind},
    )  # fmt: skip
    return row, bytes(content)


def remove_document(ctx: TenantContext, document_id: UUID, reason: str) -> None:
    row = _get(ctx, document_id, write=True)
    kind, owner_id = owner_of(row)
    if kind == "shipment":
        try:
            imports.ensure_costing_free(ctx, imports.get_shipment(ctx, owner_id, lock=True))
        except Conflict as exc:
            raise Conflict(
                "Papers of a shipment are evidence once its landed cost is submitted", code="document_fixed"
            ) from exc
    if kind == "expense" and accounting.visible_expense(ctx, owner_id, lock=True).status != "submitted":
        raise Conflict("A bill is evidence once somebody decided about the expense", code="document_fixed")
    size = row.byte_size
    ctx.db.execute(delete(Document).where(Document.tenant_id == ctx.tenant_id, Document.id == document_id))
    change_usage(ctx, -size)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "document.removed", target=("document", document_id), reason=reason,
        changes={"owner": kind, "owner_id": str(owner_id), "kind": row.kind},
    )  # fmt: skip


def check_document(tenant_id: UUID, document_id: UUID) -> None:
    """In the worker. No database connection is held while the file is checked."""
    with uow("app", tenant_id=tenant_id) as db:
        tenant = db.get_one(Tenant, tenant_id)
        raw = db.execute(
            select(DocumentBlob.content)
            .join(
                Document,
                (Document.tenant_id == DocumentBlob.tenant_id) & (Document.id == DocumentBlob.document_id),
            )
            .where(
                Document.tenant_id == tenant_id, Document.id == document_id, Document.status == "checking",
                true() if tenant.status in USABLE_STATUSES else ~true(),
            )
        ).scalar_one_or_none()  # fmt: skip
    if raw is None:
        log.info("document_check_skipped")
        return
    content = bytes(raw)
    scanned = scanner.configured()
    finding = None
    if scanned and scanner.find_malware(content):
        finding = "malware"
    if finding is None and (found := scanner.active_content(content)) != "clean":
        finding = found
    with uow("app", tenant_id=tenant_id) as db:
        row = db.execute(
            select(Document)
            .where(Document.tenant_id == tenant_id, Document.id == document_id, Document.status == "checking")
            .with_for_update()
        ).scalar_one_or_none()
        if row is None:
            return
        row.status = "blocked" if finding else "clean" if scanned else "unscanned"
        row.finding = finding
        if finding:
            # The dangerous content is not kept. What remains is that it was refused, and why.
            db.execute(
                delete(DocumentBlob).where(
                    DocumentBlob.tenant_id == tenant_id, DocumentBlob.document_id == document_id
                )
            )
            usage = db.get(UsageCounter, (tenant_id, "photo_bytes"), with_for_update=True)
            if usage is not None:
                usage.value = max(usage.value - row.byte_size, 0)
            row.byte_size = 0
            audit.record(
                db, tenant_id, None, "document.blocked", target=("document", document_id), outcome="denied",
                changes={"finding": finding}, actor_type="system",
            )  # fmt: skip
