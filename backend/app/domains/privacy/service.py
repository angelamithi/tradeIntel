"""Retention and erasure. The defaults and limits are the owner's decision recorded in ADR-0015."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, NamedTuple
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import Numeric, cast, delete, exists, func, or_, select, update
from sqlalchemy.orm import Session

from app.ai.models import AiRequest
from app.core.errors import Conflict
from app.domains.audit import service as audit
from app.domains.customers import service as customers
from app.domains.customers.models import Contact, Customer
from app.domains.documents.models import Document
from app.domains.privacy.models import PrivacyRequest, RetentionPolicy
from app.domains.purchasing.models import PurchaseOrder
from app.domains.research.models import Attachment, Survey
from app.domains.sales.models import Delivery, Invoice, SalesOrder
from app.domains.sourcing.models import SupplierContact, SupplierQuote
from app.domains.tenancy.models import UsageCounter
from app.security.authz import TenantContext

BATCH = 500
AI_QUESTION_DAYS = 90
REQUEST_DAYS = 365


class RetentionIn(BaseModel):
    """A tenant may shorten the periods, or lengthen them up to these limits."""

    version: Annotated[int, Field(ge=0)]
    contact_months: Annotated[int, Field(ge=1, le=36)]
    location_days: Annotated[int, Field(ge=1, le=180)]
    photo_months: Annotated[int, Field(ge=1, le=24)]
    rejected_photo_days: Annotated[int, Field(ge=1, le=180)]


DEFAULT = RetentionIn(version=0, contact_months=24, location_days=90, photo_months=12, rejected_photo_days=30)


class Purged(NamedTuple):
    contacts: int
    locations: int
    photos: int
    ai_questions: int
    supplier_contacts: int
    delivery_people: int  # Names of who signed for goods
    requests: int  # Names on requests that were closed long ago


def get_policy(db: Session, tenant_id: UUID) -> RetentionIn:
    row = db.get(RetentionPolicy, tenant_id)
    return RetentionIn.model_validate(row, from_attributes=True) if row else DEFAULT


def set_policy(ctx: TenantContext, body: RetentionIn) -> RetentionIn:
    ctx.lock_access()  # Serialises the first insert as well.
    before = get_policy(ctx.db, ctx.tenant_id)
    if before.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    row = ctx.db.get(RetentionPolicy, ctx.tenant_id) or RetentionPolicy(tenant_id=ctx.tenant_id)
    for name, value in body.model_dump(exclude={"version"}).items():
        setattr(row, name, value)
    row.version = body.version + 1
    ctx.db.add(row)
    ctx.db.flush()
    old, new = before.model_dump(exclude={"version"}), body.model_dump(exclude={"version"})
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "retention.changed", target=("tenant", ctx.tenant_id),
        changes={k: [old[k], new[k]] for k in old if old[k] != new[k]},
    )  # fmt: skip
    return get_policy(ctx.db, ctx.tenant_id)


def erase_people(ctx: TenantContext, customer_id: UUID, reason: str) -> int:
    """Erase the people and exact place behind a customer, for example when someone asks. The business stays."""
    customer = customers.get_customer(ctx, customer_id, lock=True)
    count = len(
        ctx.db.execute(
            delete(Contact)
            .where(Contact.tenant_id == ctx.tenant_id, Contact.customer_id == customer_id)
            .returning(Contact.id)
        ).all()
    )
    customer.latitude = customer.longitude = customer.location_agreed_at = None
    customer.version += 1
    ctx.db.execute(
        update(Delivery)
        .where(
            Delivery.tenant_id == ctx.tenant_id,
            Delivery.received_by_name.is_not(None),
            Delivery.order_id.in_(select(SalesOrder.id).where(SalesOrder.customer_id == customer_id)),
        )
        .values(received_by_name=None)
        .execution_options(synchronize_session=False)
    )
    ctx.db.flush()
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "customer.people_erased", target=("customer", customer_id),
        reason=reason, changes={"contacts": count},
    )  # fmt: skip
    return count


def apply_retention(db: Session, tenant_id: UUID) -> Purged:
    """One batch for one tenant. `db` is a ti_app session in that tenant."""
    policy = get_policy(db, tenant_id)
    now = datetime.now(UTC)

    stale = (
        select(Contact.id)
        .join(Customer, (Customer.tenant_id == Contact.tenant_id) & (Customer.id == Contact.customer_id))
        .where(
            Contact.tenant_id == tenant_id,
            func.greatest(Customer.last_activity_at, Contact.updated_at)
            < now - timedelta(days=30 * policy.contact_months),
            # Somebody who still owes money or waits for goods is still a customer.
            ~exists().where(
                Invoice.tenant_id == Contact.tenant_id,
                Invoice.customer_id == Contact.customer_id,
                Invoice.paid + Invoice.credited < Invoice.total,
            ),
            ~exists().where(
                SalesOrder.tenant_id == Contact.tenant_id,
                SalesOrder.customer_id == Contact.customer_id,
                SalesOrder.status == "confirmed",
            ),
        )
        .limit(BATCH)
    )
    contacts = len(db.execute(delete(Contact).where(Contact.id.in_(stale)).returning(Contact.id)).all())

    # Two decimals are about a kilometre: enough for a map of demand, not enough to find a home.
    coarse = (
        select(Customer.id)
        .where(
            Customer.tenant_id == tenant_id,
            Customer.latitude.is_not(None),
            Customer.location_coarsened_at.is_(None),
            Customer.location_agreed_at < now - timedelta(days=policy.location_days),
        )
        .limit(BATCH)
    )
    locations = len(
        db.execute(
            update(Customer)
            .where(Customer.id.in_(coarse))
            .values(
                latitude=func.round(cast(Customer.latitude, Numeric), 2),
                longitude=func.round(cast(Customer.longitude, Numeric), 2),
                location_coarsened_at=func.now(),
            )
            .returning(Customer.id)
            .execution_options(synchronize_session=False)
        ).all()
    )

    old = (
        select(Attachment.id)
        .join(Survey, (Survey.tenant_id == Attachment.tenant_id) & (Survey.id == Attachment.survey_id))
        .where(
            Attachment.tenant_id == tenant_id,
            or_(
                Attachment.created_at < now - timedelta(days=30 * policy.photo_months),
                (Survey.status == "rejected")
                & (Survey.reviewed_at < now - timedelta(days=policy.rejected_photo_days)),
            ),
        )
        .limit(BATCH)
    )
    sizes = (
        db.execute(delete(Attachment).where(Attachment.id.in_(old)).returning(Attachment.byte_size))
        .scalars()
        .all()
    )
    asked = (
        select(AiRequest.id)
        .where(
            AiRequest.tenant_id == tenant_id, AiRequest.created_at < now - timedelta(days=AI_QUESTION_DAYS)
        )
        .limit(BATCH)
    )
    questions = len(
        db.execute(delete(AiRequest).where(AiRequest.id.in_(asked)).returning(AiRequest.id)).all()
    )
    # People at suppliers: the same period, counted from the last order, offer or change.
    cutoff = now - timedelta(days=30 * policy.contact_months)
    recent = or_(
        *(
            exists().where(
                t.tenant_id == SupplierContact.tenant_id,
                t.supplier_id == SupplierContact.supplier_id,
                t.updated_at >= cutoff,
            )
            for t in (PurchaseOrder, SupplierQuote)
        )
    )
    unused = (
        select(SupplierContact.id)
        .where(SupplierContact.tenant_id == tenant_id, SupplierContact.updated_at < cutoff, ~recent)
        .limit(BATCH)
    )
    people = len(
        db.execute(
            delete(SupplierContact).where(SupplierContact.id.in_(unused)).returning(SupplierContact.id)
        ).all()
    )
    signed = (
        select(Delivery.id)
        .where(
            Delivery.tenant_id == tenant_id,
            Delivery.received_by_name.is_not(None),
            Delivery.delivered_on < cutoff.date(),
        )
        .limit(BATCH)
    )
    names = len(
        db.execute(
            update(Delivery)
            .where(Delivery.id.in_(signed))
            .values(received_by_name=None)
            .returning(Delivery.id)
            .execution_options(synchronize_session=False)
        ).all()
    )
    pictures = (
        select(Document.id)
        .where(
            Document.tenant_id == tenant_id,
            Document.delivery_id.is_not(None),
            Document.created_at < now - timedelta(days=30 * policy.photo_months),
        )
        .limit(BATCH)
    )
    freed = (
        db.execute(delete(Document).where(Document.id.in_(pictures)).returning(Document.byte_size))
        .scalars()
        .all()
    )
    sizes = [*sizes, *freed]
    if sizes:
        db.execute(
            update(UsageCounter)
            .where(UsageCounter.tenant_id == tenant_id, UsageCounter.metric == "photo_bytes")
            .values(value=func.greatest(UsageCounter.value - sum(sizes), 0))
        )
    closed = (
        select(PrivacyRequest.id)
        .where(
            PrivacyRequest.tenant_id == tenant_id,
            PrivacyRequest.person.is_not(None),
            PrivacyRequest.closed_at < now - timedelta(days=REQUEST_DAYS),
        )
        .limit(BATCH)
    )
    asked_for = len(
        db.execute(
            update(PrivacyRequest)
            .where(PrivacyRequest.id.in_(closed))
            .values(person=None, contact=None, details=None)
            .returning(PrivacyRequest.id)
            .execution_options(synchronize_session=False)
        ).all()
    )
    purged = Purged(contacts, locations, len(sizes), questions, people, names, asked_for)
    if any(purged):
        audit.record(
            db, tenant_id, None, "retention.applied", target=("tenant", tenant_id), changes=purged._asdict(),
            actor_type="system",
        )  # fmt: skip
    return purged
