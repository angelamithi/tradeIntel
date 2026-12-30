"""A customer that was recorded twice. Everything moves to the one that is kept; the other is archived."""

from uuid import UUID

from sqlalchemy import func, select, update

from app.core.errors import Conflict, Unprocessable
from app.domains.audit import service as audit
from app.domains.customers import service
from app.domains.customers.models import Assignment, Contact, Customer, FollowUp
from app.domains.inventory.models import Reservation
from app.domains.research.models import Survey
from app.domains.sales.models import CustomerPayment, Quotation, SalesOrder
from app.security.authz import TenantContext

MAX_CONTACTS = 3


def merge(ctx: TenantContext, source_id: UUID, target_id: UUID) -> Customer:
    ctx.check("customer:update")
    if source_id == target_id:
        raise Unprocessable("Choose another customer", code="same_customer")
    # In one order, so that two merges cannot wait for each other
    rows = {i: service.get_customer(ctx, i, lock=True) for i in sorted((source_id, target_id))}
    source, target = rows[source_id], rows[target_id]
    for c in (source, target):
        ctx.check("customer:read_all", c.branch_id)
        if c.status == "archived":
            raise Conflict("An archived customer cannot be merged", code="customer_archived")
    t = ctx.tenant_id
    for model in (SalesOrder, Quotation, CustomerPayment):
        used = select(model.id).where(model.tenant_id == t, model.customer_id == source_id)
        if ctx.db.execute(used.limit(1)).first():
            # Documents carry the name and account they were made for, so they stay where they are.
            raise Conflict(
                "This customer has sales documents. Keep this one and merge the other into it",
                code="customer_has_documents",
            )
    moved: dict[str, int] = {}
    for name, table in (("surveys", Survey), ("follow_ups", FollowUp), ("reservations", Reservation)):
        moved[name] = len(
            ctx.db.execute(
                update(table)
                .where(table.tenant_id == t, table.customer_id == source_id)
                .values(customer_id=target_id)
                .returning(table.id)
                .execution_options(synchronize_session=False)
            ).all()
        )
    active = (Assignment.tenant_id == t) & Assignment.ended_at.is_(None)
    already = select(Assignment.membership_id).where(active, Assignment.customer_id == target_id)
    ctx.db.execute(
        update(Assignment)
        .where(active, Assignment.customer_id == source_id, Assignment.membership_id.in_(already))
        .values(ended_at=func.now())
        .execution_options(synchronize_session=False)
    )
    ctx.db.execute(
        update(Assignment)
        .where(active, Assignment.customer_id == source_id)
        .values(customer_id=target_id)
        .execution_options(synchronize_session=False)
    )
    contacts = list(
        ctx.db.execute(
            select(Contact)
            .where(Contact.tenant_id == t, Contact.customer_id.in_((source_id, target_id)))
            .order_by(Contact.customer_id != target_id, Contact.created_at, Contact.id)
        ).scalars()
    )
    kept, phones = 0, set()
    for person in contacts:
        if person.customer_id == target_id:
            kept += 1
        elif kept < MAX_CONTACTS and (person.phone is None or person.phone not in phones):
            person.customer_id, kept = target_id, kept + 1
        else:  # No more than one customer may have. Not kept twice either
            ctx.db.delete(person)
        phones.add(person.phone)
    if target.latitude is None and source.latitude is not None:
        for name in ("latitude", "longitude", "location_agreed_at", "location_coarsened_at"):
            setattr(target, name, getattr(source, name))
    source.latitude = source.longitude = source.location_agreed_at = None
    target.last_activity_at = max(target.last_activity_at, source.last_activity_at)
    source.status, source.merged_into_id = "archived", target_id
    source.version += 1
    target.version += 1
    ctx.db.flush()
    ctx.db.refresh(target)
    audit.record(
        ctx.db, t, ctx.user_id, "customer.merged", target=("customer", source_id),
        changes={"into": str(target_id), "name": [source.name, target.name], **moved},
    )  # fmt: skip
    return target
