"""Requests of people about their own data, notices, and the record of what is done with personal data.

The days to answer are those of the Kenyan Data Protection (General) Regulations, 2021, as understood by the
implementer. They are a proposal: a qualified person has to confirm them.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, or_, select

from app.core.errors import Conflict, NotFound, Unprocessable
from app.domains.audit import service as audit
from app.domains.customers import service as customers
from app.domains.customers.models import Contact, Customer
from app.domains.privacy.models import PrivacyNotice, PrivacyRequest, ProcessingActivity
from app.domains.purchasing.service import next_number
from app.domains.research.models import Attachment, Survey
from app.domains.sales.models import CustomerPayment, CustomerTerms, Delivery, Invoice, SalesOrder
from app.domains.sourcing.models import Supplier, SupplierContact
from app.domains.sourcing.service import today
from app.domains.tenancy.schemas import Name, Version
from app.security.authz import TenantContext

Kind = Literal["access", "copy", "correction", "erasure", "objection"]
Basis = Literal[
    "consent", "contract", "legal_obligation", "vital_interests", "public_interest", "legitimate_interests"
]
Language = Literal["en", "sw"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Needed = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
DAYS: dict[Kind, int] = {"access": 7, "correction": 14, "erasure": 14, "objection": 14, "copy": 30}


class PrivacyRequestIn(BaseModel):
    kind: Kind
    person: Name
    contact: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
    details: Text = ""
    customer_id: UUID | None = None
    received_on: date


class CloseRequestIn(BaseModel):
    done: bool  # False: refused, for a reason that the law allows
    identity_note: Text = ""
    outcome: Needed

    @model_validator(mode="after")
    def _identity(self) -> Self:
        if self.done and len(self.identity_note) < 3:
            raise ValueError("say how you checked who asked")
        return self


class PrivacyRequestOut(BaseModel):
    id: UUID
    number: str
    kind: Kind
    person: str | None
    contact: str | None
    details: str | None
    customer_id: UUID | None
    customer_name: str | None
    received_on: date
    due_on: date
    is_late: bool
    status: Literal["open", "done", "refused"]
    identity_note: str
    outcome: str | None
    created_at: datetime
    closed_at: datetime | None


class FindIn(BaseModel):
    """In the body, because addresses of pages end up in logs."""

    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=60)]


class Found(BaseModel):
    where: Literal[
        "customer", "customer_contact", "supplier_contact", "delivery", "invoice_details", "request"
    ]
    id: UUID  # Of the customer, supplier, delivery or request
    name: str
    detail: str


class NoticeIn(BaseModel):
    language: Language
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=40, max_length=3000)]


class PrivacyNoticeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    language: Language
    version: int
    text: str
    published_at: datetime


class ActivityIn(BaseModel):
    name: Name
    purpose: Needed
    basis: Basis
    people: Needed
    data: Needed
    recipients: Text = ""
    kept_for: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
    abroad: Text = ""
    reviewed_on: date | None = None


class ActivityPut(ActivityIn):
    version: Version
    is_active: bool = True


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    purpose: str
    basis: Basis
    people: str
    data: str
    recipients: str
    kept_for: str
    abroad: str
    reviewed_on: Annotated[date | None, Field()]
    is_active: bool
    version: int


def _audit(ctx: TenantContext, action: str, target: str, id_: UUID, **changes: object) -> None:
    """Never the name of the person: the trail is kept longer than the request."""
    audit.record(ctx.db, ctx.tenant_id, ctx.user_id, action, target=(target, id_), changes=changes)


# --- Requests -------------------------------------------------------------------------------------------


def create_request(ctx: TenantContext, body: PrivacyRequestIn) -> UUID:
    if body.received_on > today(ctx):
        raise Unprocessable("The date is in the future", code="future_date")
    if body.customer_id:
        customers.get_customer(ctx, body.customer_id)
    row = PrivacyRequest(
        id=uuid4(), tenant_id=ctx.tenant_id, number=next_number(ctx, "DP"), status="open",
        due_on=body.received_on + timedelta(days=DAYS[body.kind]), created_by=ctx.user_id,
        **body.model_dump(),
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    _audit(ctx, "privacy_request.received", "privacy_request", row.id, number=row.number, kind=row.kind)
    return row.id


def close_request(ctx: TenantContext, request_id: UUID, body: CloseRequestIn) -> None:
    row = ctx.db.execute(
        select(PrivacyRequest)
        .where(PrivacyRequest.tenant_id == ctx.tenant_id, PrivacyRequest.id == request_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Request not found", code="privacy_request_not_found")
    if row.status != "open":
        raise Conflict("This request was closed already", code="invalid_transition")
    row.status = "done" if body.done else "refused"
    row.identity_note, row.outcome = body.identity_note, body.outcome
    row.closed_by, row.closed_at = ctx.user_id, datetime.now(UTC)
    ctx.db.flush()
    _audit(ctx, f"privacy_request.{row.status}", "privacy_request", row.id, number=row.number, kind=row.kind)


def requests(ctx: TenantContext) -> Any:
    return (
        select(PrivacyRequest, Customer.name)
        .outerjoin(
            Customer,
            (Customer.tenant_id == PrivacyRequest.tenant_id) & (Customer.id == PrivacyRequest.customer_id),
        )
        .where(PrivacyRequest.tenant_id == ctx.tenant_id)
    )


def request_out(ctx: TenantContext, row: Any) -> PrivacyRequestOut:
    r, name = row
    return PrivacyRequestOut(
        id=r.id, number=r.number, kind=r.kind, person=r.person, contact=r.contact, details=r.details,
        customer_id=r.customer_id, customer_name=name, received_on=r.received_on, due_on=r.due_on,
        is_late=r.status == "open" and r.due_on < today(ctx), status=r.status, identity_note=r.identity_note,
        outcome=r.outcome, created_at=r.created_at, closed_at=r.closed_at,
    )  # fmt: skip


def find(ctx: TenantContext, body: FindIn) -> list[Found]:
    """Where a name or number appears. Records that this was done, but not what was looked for."""
    db, t, q = ctx.db, ctx.tenant_id, body.text
    digits = "".join(c for c in q if c.isdigit()).removeprefix("0")

    def like(*columns: Any) -> Any:
        return or_(*(c.icontains(q, autoescape=True) for c in columns))

    def phone(column: Any) -> Any:
        return column.contains(digits) if len(digits) >= 6 else like(column)

    out = []
    for c in db.execute(
        select(Customer).where(Customer.tenant_id == t, like(Customer.name, Customer.landmark)).limit(20)
    ).scalars():
        out.append(Found(where="customer", id=c.id, name=c.name, detail=c.town))
    for person, customer in db.execute(
        select(Contact, Customer)
        .join(Customer, (Customer.tenant_id == Contact.tenant_id) & (Customer.id == Contact.customer_id))
        .where(Contact.tenant_id == t, or_(like(Contact.name), phone(Contact.phone)))
        .limit(20)
    ):
        detail = ", ".join(x for x in (person.name, person.job_role, person.phone) if x)
        out.append(Found(where="customer_contact", id=customer.id, name=customer.name, detail=detail))
    for p, supplier in db.execute(
        select(SupplierContact, Supplier)
        .join(
            Supplier,
            (Supplier.tenant_id == SupplierContact.tenant_id) & (Supplier.id == SupplierContact.supplier_id),
        )
        .where(
            SupplierContact.tenant_id == t,
            or_(like(SupplierContact.name, SupplierContact.email), phone(SupplierContact.phone)),
        )
        .limit(20)
    ):
        detail = ", ".join(x for x in (p.name, p.job_role, p.email, p.phone) if x)
        out.append(Found(where="supplier_contact", id=supplier.id, name=supplier.name, detail=detail))
    for d in db.execute(
        select(Delivery).where(Delivery.tenant_id == t, like(Delivery.received_by_name)).limit(20)
    ).scalars():
        out.append(Found(where="delivery", id=d.id, name=d.number, detail=d.received_by_name or ""))
    for terms, customer in db.execute(
        select(CustomerTerms, Customer)
        .join(
            Customer,
            (Customer.tenant_id == CustomerTerms.tenant_id) & (Customer.id == CustomerTerms.customer_id),
        )
        .where(CustomerTerms.tenant_id == t, like(CustomerTerms.billing_name, CustomerTerms.tax_pin))
        .limit(20)
    ):  # fmt: skip
        out.append(
            Found(where="invoice_details", id=customer.id, name=customer.name, detail=terms.billing_name)
        )
    for r in db.execute(
        select(PrivacyRequest)
        .where(PrivacyRequest.tenant_id == t, like(PrivacyRequest.person, PrivacyRequest.contact))
        .limit(20)
    ).scalars():
        out.append(Found(where="request", id=r.id, name=r.number, detail=r.person or ""))
    audit.record(
        db, t, ctx.user_id, "privacy.searched", target=("tenant", t), changes={"found": len(out)}
    )  # fmt: skip
    return out


def copy_of_customer(ctx: TenantContext, customer_id: UUID) -> dict[str, Any]:
    """What is kept about a customer and the people there, to give to the person who asks."""
    c = customers.get_customer(ctx, customer_id)
    db = ctx.db

    def of(model: Any) -> tuple[Any, Any]:
        return model.tenant_id == ctx.tenant_id, model.customer_id == customer_id

    people = db.execute(select(Contact).where(*of(Contact)).order_by(Contact.created_at)).scalars()
    terms = db.execute(select(CustomerTerms).where(*of(CustomerTerms))).scalar_one_or_none()
    visits = db.execute(select(Survey).where(*of(Survey)).order_by(Survey.visited_at)).scalars().all()
    photos = db.execute(
        select(func.count()).where(
            Attachment.tenant_id == ctx.tenant_id, Attachment.survey_id.in_([v.id for v in visits])
        )
    ).scalar_one()
    signed = db.execute(
        select(Delivery.number, Delivery.received_by_name, Delivery.delivered_on)
        .join(SalesOrder, (SalesOrder.tenant_id == Delivery.tenant_id) & (SalesOrder.id == Delivery.order_id))
        .where(SalesOrder.tenant_id == ctx.tenant_id, SalesOrder.customer_id == customer_id)
        .order_by(Delivery.created_at)
    ).all()
    invoices = db.execute(select(Invoice).where(*of(Invoice)).order_by(Invoice.issued_on)).scalars()
    paid = db.execute(
        select(CustomerPayment).where(*of(CustomerPayment)).order_by(CustomerPayment.received_on)
    ).scalars()
    _audit(ctx, "privacy.copy_made", "customer", customer_id)
    return {
        "made_at": datetime.now(UTC).isoformat(),
        "organisation": ctx.tenant.name,
        "business": {
            "name": c.name, "type": c.business_type, "town": c.town, "area": c.area, "landmark": c.landmark,
            "latitude": c.latitude, "longitude": c.longitude, "location_agreed_at": c.location_agreed_at,
            "first_recorded": c.created_at,
        },
        "people": [
            {"name": p.name, "role": p.job_role, "phone": p.phone, "told_about_this": p.notice_given_at}
            for p in people
        ],
        "invoice_details": terms
        and {"name": terms.billing_name, "address": terms.billing_address, "tax_pin": terms.tax_pin},
        "visits": [{"on": v.visited_at, "notes": v.notes} for v in visits],
        "photos_kept": photos,
        "deliveries": [{"number": n, "received_by": who, "on": day} for n, who, day in signed],
        "invoices": [{"number": i.number, "on": i.issued_on, "total": i.total} for i in invoices],
        "payments": [
            {"number": p.number, "on": p.received_on, "amount": p.amount, "reference": p.reference}
            for p in paid
        ],
    }  # fmt: skip


# --- Notices --------------------------------------------------------------------------------------------


def current_notices(ctx: TenantContext) -> list[PrivacyNoticeOut]:
    rows = ctx.db.execute(
        select(PrivacyNotice)
        .distinct(PrivacyNotice.language)
        .where(PrivacyNotice.tenant_id == ctx.tenant_id)
        .order_by(PrivacyNotice.language, PrivacyNotice.version.desc())
    ).scalars()
    return [PrivacyNoticeOut.model_validate(r) for r in rows]


def publish_notice(ctx: TenantContext, body: NoticeIn) -> list[PrivacyNoticeOut]:
    ctx.lock_access()
    last = ctx.db.execute(
        select(func.max(PrivacyNotice.version)).where(
            PrivacyNotice.tenant_id == ctx.tenant_id, PrivacyNotice.language == body.language
        )
    ).scalar_one()
    row = PrivacyNotice(
        id=uuid4(), tenant_id=ctx.tenant_id, language=body.language, version=(last or 0) + 1, text=body.text,
        published_by=ctx.user_id,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    _audit(
        ctx, "privacy_notice.published", "privacy_notice", row.id, language=row.language, version=row.version
    )
    return current_notices(ctx)


# --- What we do with personal data ----------------------------------------------------------------------


def save_activity(ctx: TenantContext, body: ActivityIn, activity_id: UUID | None = None) -> UUID:
    taken = select(ProcessingActivity.id).where(
        ProcessingActivity.tenant_id == ctx.tenant_id,
        func.lower(ProcessingActivity.name) == body.name.lower(),
    )  # fmt: skip
    if activity_id is None:
        if ctx.db.execute(taken).first():
            raise Conflict("There is an entry with this name", code="name_taken")
        row = ProcessingActivity(id=uuid4(), tenant_id=ctx.tenant_id, **body.model_dump())
        ctx.db.add(row)
    else:
        found = ctx.db.execute(
            select(ProcessingActivity)
            .where(ProcessingActivity.tenant_id == ctx.tenant_id, ProcessingActivity.id == activity_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if found is None:
            raise NotFound("Entry not found", code="activity_not_found")
        row = found
        if isinstance(body, ActivityPut) and row.version != body.version:
            raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
        if ctx.db.execute(taken.where(ProcessingActivity.id != activity_id)).first():
            raise Conflict("There is an entry with this name", code="name_taken")
        for name, value in body.model_dump(exclude={"version"}).items():
            setattr(row, name, value)
        row.version += 1
    ctx.db.flush()
    _audit(ctx, "processing.recorded", "processing_activity", row.id, name=row.name, basis=row.basis)
    return row.id
