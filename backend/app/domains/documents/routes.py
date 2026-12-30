import re
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Response
from sqlalchemy import select

from app.api.deps import require
from app.domains.access.schemas import ReasonIn
from app.domains.documents import service
from app.domains.documents.models import Document
from app.domains.documents.schemas import DocumentIn, DocumentOut, OwnerKind
from app.domains.identity.models import User
from app.security.authz import TenantContext

router = APIRouter(prefix="/documents", tags=["documents"])
# The service checks the permission that fits the owner of the file.
Read = Annotated[TenantContext, require(*service.READ)]
Write = Annotated[TenantContext, require(*service.WRITE)]


def _out(ctx: TenantContext, rows: list[Document]) -> list[DocumentOut]:
    people = {
        i: n
        for i, n in ctx.db.execute(
            select(User.id, User.full_name).where(User.id.in_({r.uploaded_by for r in rows}))
        )
    }
    fields = [f for f in DocumentOut.model_fields if f != "uploaded_by_name"]
    return [
        DocumentOut(uploaded_by_name=people[r.uploaded_by], **{f: getattr(r, f) for f in fields})
        for r in rows
    ]


@router.get("")
def list_documents(owner: OwnerKind, owner_id: UUID, ctx: Read) -> list[DocumentOut]:
    return _out(ctx, service.list_documents(ctx, owner, owner_id))


@router.post("", status_code=201)
def add_document(body: DocumentIn, ctx: Write) -> DocumentOut:
    """PDF, JPEG, PNG or WebP up to 5 MB. Safe to repeat with the same ID and file."""
    id_ = service.add_document(ctx, body)
    ctx.db.expire_all()
    return _out(ctx, [ctx.db.execute(select(Document).where(Document.id == id_)).scalar_one()])[0]


@router.get(
    "/{document_id}/content",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def get_content(document_id: UUID, ctx: Read) -> Response:
    """Authorised on every request. Always a download, never shown inside the application."""
    row, content = service.read_document(ctx, document_id)
    name = re.sub(r"[^A-Za-z0-9 _.-]+", "", row.title).strip(" .") or "document"
    suffix = ".pdf" if row.media_type == "application/pdf" else ".jpg"
    headers: dict[str, Any] = {
        "Content-Disposition": f'attachment; filename="{name.removesuffix(suffix)}{suffix}"',
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "Cache-Control": "no-store",
    }
    return Response(content, media_type=row.media_type, headers=headers)


@router.post("/{document_id}/remove", status_code=204)
def remove_document(document_id: UUID, body: ReasonIn, ctx: Write) -> None:
    service.remove_document(ctx, document_id, body.reason)
