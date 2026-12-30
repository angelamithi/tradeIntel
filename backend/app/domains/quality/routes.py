"""Samples from suppliers and quality checks. Results are what a person found; the software judges nothing."""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import select

from app.api.deps import require
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.pagination import Page, PageParams, fetch_page, page_params
from app.domains.access.schemas import Reason
from app.domains.audit import service as audit
from app.domains.catalogue.models import AttributeDefinition, Product, Variant
from app.domains.identity.models import User
from app.domains.purchasing.models import PurchaseOrderItem, Receipt, ReceiptItem
from app.domains.quality.models import Inspection, Sample
from app.domains.sourcing.models import Supplier
from app.domains.sourcing.schemas import Line
from app.domains.sourcing.service import get_supplier, today
from app.security.authz import TenantContext

router = APIRouter(tags=["quality"])
Read = Annotated[TenantContext, require("quality:record", "supplier:read_cost")]
Record = Annotated[TenantContext, require("quality:record")]
Value = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class SampleIn(BaseModel):
    supplier_id: UUID
    variant_id: UUID
    requested_on: date
    note: Line = ""


class ReceivedIn(BaseModel):
    received_on: date


class MeasurementIn(BaseModel):
    code: Annotated[str, StringConstraints(max_length=40)]
    value: Value


class InspectionIn(BaseModel):
    sample_id: UUID | None = None
    receipt_item_id: UUID | None = None
    result: Literal["passed", "failed"]
    checked_on: date
    checked_units: Annotated[int, Field(ge=1, le=1_000_000)]
    defective_units: Annotated[int, Field(ge=0)] = 0
    measurements: Annotated[list[MeasurementIn], Field(max_length=30)] = []
    note: Reason

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.sample_id is None) == (self.receipt_item_id is None):
            raise ValueError("check either a sample or received goods")
        if self.defective_units > self.checked_units:
            raise ValueError("more units are defective than were checked")
        return self


class MeasurementOut(BaseModel):
    code: str
    label: str
    unit_label: str | None
    expected: str | None  # From the catalogue on the day of the check
    measured: str


class InspectionOut(BaseModel):
    id: UUID
    sample_id: UUID | None
    receipt_item_id: UUID | None
    result: str
    checked_on: date
    checked_units: int
    defective_units: int
    defect_percent: Decimal
    measurements: list[MeasurementOut]
    note: str
    inspected_by_name: str
    created_at: datetime


class SampleOut(BaseModel):
    id: UUID
    supplier_id: UUID
    supplier_name: str
    variant_id: UUID
    product: str
    status: Literal["requested", "received", "passed", "failed", "cancelled"]
    requested_on: date
    received_on: date | None
    note: str
    created_at: datetime
    inspections: list[InspectionOut]


def _samples(ctx: TenantContext) -> Any:
    return (
        select(Sample, Supplier.name, Product.name, Variant.name)
        .join(Supplier, (Supplier.tenant_id == Sample.tenant_id) & (Supplier.id == Sample.supplier_id))
        .join(Variant, (Variant.tenant_id == Sample.tenant_id) & (Variant.id == Sample.variant_id))
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(Sample.tenant_id == ctx.tenant_id)
    )


def _inspections(ctx: TenantContext, condition: Any) -> list[InspectionOut]:
    rows = ctx.db.execute(
        select(Inspection, User.full_name)
        .join(User, User.id == Inspection.inspected_by)
        .where(Inspection.tenant_id == ctx.tenant_id, condition)
        .order_by(Inspection.created_at, Inspection.id)
    )
    skip = ("inspected_by_name", "defect_percent")
    return [
        InspectionOut(
            **{f: getattr(i, f) for f in InspectionOut.model_fields if f not in skip},
            defect_percent=round(Decimal(i.defective_units) * 100 / i.checked_units, 1),
            inspected_by_name=name,
        )
        for i, name in rows
    ]


def _sample_out(ctx: TenantContext, rows: Sequence[Any]) -> list[SampleOut]:
    checks: dict[UUID | None, list[InspectionOut]] = {}
    for i in _inspections(ctx, Inspection.sample_id.in_([r[0].id for r in rows])):
        checks.setdefault(i.sample_id, []).append(i)
    return [
        SampleOut(
            id=s.id, supplier_id=s.supplier_id, supplier_name=supplier, variant_id=s.variant_id,
            product=f"{product}, {variant}", status=s.status, requested_on=s.requested_on, received_on=s.received_on,
            note=s.note, created_at=s.created_at, inspections=checks.get(s.id, []),
        )
        for s, supplier, product, variant in rows
    ]  # fmt: skip


def _sample(ctx: TenantContext, sample_id: UUID) -> SampleOut:
    rows = ctx.db.execute(_samples(ctx).where(Sample.id == sample_id)).all()
    if not rows:
        raise NotFound("Sample not found", code="sample_not_found")
    return _sample_out(ctx, rows)[0]


def _lock(ctx: TenantContext, sample_id: UUID) -> Sample:
    row = ctx.db.execute(
        select(Sample).where(Sample.tenant_id == ctx.tenant_id, Sample.id == sample_id).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Sample not found", code="sample_not_found")
    return row


def _past(ctx: TenantContext, day: date) -> None:
    if day > today(ctx):
        raise Unprocessable("The date is in the future", code="future_date")


def _audit(ctx: TenantContext, action: str, kind: str, id_: UUID, changes: dict[str, Any]) -> None:
    audit.record(ctx.db, ctx.tenant_id, ctx.user_id, action, target=(kind, id_), changes=changes)


@router.get("/samples")
def list_samples(
    ctx: Read, page: Annotated[PageParams, Depends(page_params)], supplier_id: UUID | None = None
) -> Page[SampleOut]:
    stmt = _samples(ctx)
    if supplier_id:
        stmt = stmt.where(Sample.supplier_id == supplier_id)
    rows, cursor = fetch_page(ctx.db, stmt, Sample, page)
    return Page(items=_sample_out(ctx, rows), next_cursor=cursor)


@router.post("/samples", status_code=201)
def request_sample(body: SampleIn, ctx: Record) -> SampleOut:
    get_supplier(ctx, body.supplier_id)
    found = select(Variant.id).where(Variant.tenant_id == ctx.tenant_id, Variant.id == body.variant_id)
    if not ctx.db.execute(found).first():
        raise NotFound("Product not found", code="unknown_product")
    _past(ctx, body.requested_on)
    row = Sample(
        id=uuid4(), tenant_id=ctx.tenant_id, status="requested", created_by=ctx.user_id, **body.model_dump()
    )
    ctx.db.add(row)
    ctx.db.flush()
    _audit(ctx, "sample.requested", "sample", row.id, {"supplier_id": str(body.supplier_id)})
    return _sample(ctx, row.id)


@router.post("/samples/{sample_id}/receive")
def receive_sample(sample_id: UUID, body: ReceivedIn, ctx: Record) -> SampleOut:
    row = _lock(ctx, sample_id)
    if row.status != "requested":
        raise Conflict(f"This sample is already {row.status}", code="invalid_transition")
    _past(ctx, body.received_on)
    if body.received_on < row.requested_on:
        raise Unprocessable("The sample cannot arrive before it was requested", code="dates_out_of_order")
    row.status, row.received_on = "received", body.received_on
    ctx.db.flush()
    _audit(ctx, "sample.received", "sample", row.id, {})
    return _sample(ctx, sample_id)


@router.post("/samples/{sample_id}/cancel")
def cancel_sample(sample_id: UUID, ctx: Record) -> SampleOut:
    row = _lock(ctx, sample_id)
    if row.status != "requested":
        raise Conflict(f"This sample is already {row.status}", code="invalid_transition")
    row.status = "cancelled"
    ctx.db.flush()
    _audit(ctx, "sample.cancelled", "sample", row.id, {})
    return _sample(ctx, sample_id)


def _measured(ctx: TenantContext, variant_id: UUID, given: Sequence[MeasurementIn]) -> list[dict[str, Any]]:
    variant, category_id = ctx.db.execute(
        select(Variant, Product.category_id)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(Variant.tenant_id == ctx.tenant_id, Variant.id == variant_id)
    ).one()
    known = {
        a.code: a
        for a in ctx.db.execute(
            select(AttributeDefinition).where(
                AttributeDefinition.tenant_id == ctx.tenant_id, AttributeDefinition.category_id == category_id
            )
        ).scalars()
    }
    if len({m.code for m in given}) != len(given) or {m.code for m in given} - known.keys():
        raise Unprocessable("Measure attributes of this category, each once", code="unknown_attribute")
    out = []
    for m in given:
        expected = variant.attributes.get(m.code)
        out.append(
            {
                "code": m.code, "label": known[m.code].label, "unit_label": known[m.code].unit_label,
                "expected": None if expected is None else str(expected), "measured": m.value,
            }
        )  # fmt: skip
    return out


@router.post("/inspections", status_code=201)
def record_inspection(body: InspectionIn, ctx: Record) -> InspectionOut:
    """A sample gets the result of its latest check. Checks of received goods inform, and change no quantity."""
    _past(ctx, body.checked_on)
    if body.sample_id:
        sample = _lock(ctx, body.sample_id)
        if sample.status not in ("received", "passed", "failed"):
            raise Conflict("Only a sample that arrived can be checked", code="invalid_transition")
        variant_id = sample.variant_id
        sample.status = body.result
    else:
        found = ctx.db.execute(
            select(PurchaseOrderItem.variant_id, ReceiptItem.received, Receipt.voided_at)
            .join(
                ReceiptItem,
                (ReceiptItem.tenant_id == PurchaseOrderItem.tenant_id)
                & (ReceiptItem.order_item_id == PurchaseOrderItem.id),
            )
            .join(
                Receipt, (Receipt.tenant_id == ReceiptItem.tenant_id) & (Receipt.id == ReceiptItem.receipt_id)
            )
            .where(ReceiptItem.tenant_id == ctx.tenant_id, ReceiptItem.id == body.receipt_item_id)
        ).one_or_none()
        if found is None:
            raise NotFound("Received goods not found", code="receipt_not_found")
        if found.voided_at:
            raise Conflict("This receipt is voided", code="invalid_transition")
        if body.checked_units > found.received:
            raise Unprocessable("More units were checked than arrived", code="too_many_checked")
        variant_id = found.variant_id
    row = Inspection(
        id=uuid4(), tenant_id=ctx.tenant_id, inspected_by=ctx.user_id,
        measurements=_measured(ctx, variant_id, body.measurements), **body.model_dump(exclude={"measurements"}),
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    _audit(ctx, "inspection.recorded", "inspection", row.id, {"result": body.result})
    return _inspections(ctx, Inspection.id == row.id)[0]


@router.get("/receipts/{receipt_id}/inspections")
def list_receipt_inspections(receipt_id: UUID, ctx: Read) -> list[InspectionOut]:
    items = select(ReceiptItem.id).where(
        ReceiptItem.tenant_id == ctx.tenant_id, ReceiptItem.receipt_id == receipt_id
    )
    return _inspections(ctx, Inspection.receipt_item_id.in_(items))
