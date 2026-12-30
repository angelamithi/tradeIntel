import base64
import binascii
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints, WithJsonSchema

OwnerKind = Literal["supplier", "product", "order", "shipment", "sample", "delivery", "expense"]
DocumentKind = Literal[
    "quotation", "proforma", "invoice", "packing_list", "transport_document", "customs_entry", "certificate",
    "insurance", "payment_proof", "photo", "other",
]  # fmt: skip


def _decode(value: object) -> bytes:
    if not isinstance(value, str):
        raise ValueError("must be base64 text")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("must be base64 text") from exc


class DocumentIn(BaseModel):
    id: UUID  # Chosen by the sender, so that a repeated upload is recognised
    owner: OwnerKind
    owner_id: UUID
    kind: DocumentKind
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
    content: Annotated[
        bytes,
        BeforeValidator(_decode),
        Field(min_length=20),
        WithJsonSchema({"type": "string", "contentEncoding": "base64", "minLength": 28}),
    ]


class DocumentOut(BaseModel):
    id: UUID
    kind: str
    title: str
    media_type: str
    byte_size: int
    status: Literal["checking", "clean", "unscanned", "blocked"]
    finding: str | None
    uploaded_by_name: str
    created_at: datetime
