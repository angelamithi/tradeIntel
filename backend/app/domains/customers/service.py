"""Customers and who may see them.

A person with customer:read_all sees every customer, or those of their branches. A person with customer:read_own
sees those they added, those assigned to them and those in towns assigned to them.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import phonenumbers
from sqlalchemy import ColumnElement, delete, false, func, or_, select, true

from app.core.errors import Conflict, NotFound, Unprocessable
from app.domains.access.models import Membership
from app.domains.audit import service as audit
from app.domains.customers.models import Assignment, Contact, Customer, FollowUp
from app.domains.customers.schemas import (
    ContactIn,
    ContactOut,
    CustomerAssignmentIn,
    CustomerBase,
    CustomerIn,
    CustomerOut,
    CustomerPatch,
    FollowUpIn,
    LocationIn,
    SimilarCustomer,
)
from app.domains.tenancy.models import Branch
from app.domains.tenancy.service import apply_changes
from app.security.authz import TenantContext, compute_grants

SIMILARITY = 0.6


def _now() -> datetime:
    return datetime.now(UTC)


def _own(ctx: TenantContext) -> ColumnElement[bool]:
    active = (Assignment.tenant_id == ctx.tenant_id) & (Assignment.membership_id == ctx.membership_id)
    active &= Assignment.ended_at.is_(None)
    return or_(
        Customer.created_by == ctx.membership_id,
        Customer.id.in_(select(Assignment.customer_id).where(active, Assignment.customer_id.is_not(None))),
        func.lower(Customer.town).in_(
            select(func.lower(Assignment.town)).where(active, Assignment.town.is_not(None))
        ),
    )


def visible(ctx: TenantContext) -> ColumnElement[bool]:
    branches = ctx.grants.branch_filter("customer:read_all")
    if branches is None:
        return true()
    allowed: list[ColumnElement[bool]] = [false()]
    if branches:
        allowed.append(Customer.branch_id.in_(branches))
    if ctx.grants.has("customer:read_own"):
        allowed.append(_own(ctx))
    return or_(*allowed)


def get_customer(ctx: TenantContext, customer_id: UUID, *, lock: bool = False) -> Customer:
    stmt = select(Customer).where(
        Customer.tenant_id == ctx.tenant_id, Customer.id == customer_id, visible(ctx)
    )
    customer = ctx.db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
    if customer is None:
        raise NotFound("Customer not found", code="customer_not_found")
    return customer


def normalise_phone(ctx: TenantContext, raw: str) -> str:
    try:
        number = phonenumbers.parse(raw, ctx.tenant.country_code)
    except phonenumbers.NumberParseException as exc:
        raise Unprocessable("The phone number is not valid", code="invalid_phone") from exc
    if not phonenumbers.is_valid_number(number):
        raise Unprocessable("The phone number is not valid", code="invalid_phone")
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def find_similar(ctx: TenantContext, name: str, town: str, phones: Sequence[str]) -> list[SimilarCustomer]:
    """Same phone, or a similar name in the same town. Shows name and town only, even of others' customers."""
    same_phone = select(Contact.customer_id).where(
        Contact.tenant_id == ctx.tenant_id, Contact.phone.in_(phones)
    )
    rows = ctx.db.execute(
        select(Customer.id, Customer.name, Customer.town)
        .where(
            Customer.tenant_id == ctx.tenant_id,
            Customer.status != "archived",
            or_(
                Customer.id.in_(same_phone),
                (func.lower(Customer.town) == town.lower())
                & (func.similarity(func.lower(Customer.name), name.lower()) >= SIMILARITY),
            ),
        )
        .limit(5)
    )
    return [SimilarCustomer(id=i, name=n, town=t) for i, n, t in rows]


def _set_location(customer: Customer, location: LocationIn | None) -> None:
    customer.latitude = location.latitude if location else None
    customer.longitude = location.longitude if location else None
    customer.location_agreed_at = _now() if location else None
    customer.location_coarsened_at = None


def _check_branch(ctx: TenantContext, branch_id: UUID | None) -> None:
    if branch_id is None:
        return
    found = ctx.db.execute(
        select(Branch.id).where(Branch.tenant_id == ctx.tenant_id, Branch.id == branch_id, Branch.is_active)
    ).first()
    if not found:
        raise Unprocessable("Branch not found", code="unknown_branch")


def _write_contacts(ctx: TenantContext, customer_id: UUID, contacts: Sequence[ContactIn]) -> None:
    ctx.db.add_all(
        Contact(
            tenant_id=ctx.tenant_id,
            customer_id=customer_id,
            name=c.name or None,
            job_role=c.job_role or None,
            phone=normalise_phone(ctx, c.phone) if c.phone else None,
            notice_given_at=_now(),
        )
        for c in contacts
    )


def insert_customer(ctx: TenantContext, body: CustomerBase, customer_id: UUID | None = None) -> Customer:
    _check_branch(ctx, body.branch_id)
    customer = Customer(
        id=customer_id or uuid4(),
        tenant_id=ctx.tenant_id,
        created_by=ctx.membership_id,
        **body.model_dump(include={"name", "business_type", "town", "area", "landmark", "branch_id"}),
    )
    _set_location(customer, body.location)
    ctx.db.add(customer)
    ctx.db.flush()
    _write_contacts(ctx, customer.id, body.contacts)
    ctx.db.flush()
    ctx.db.refresh(customer)
    # No personal data in the trail: only that contacts were recorded.
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "customer.created", target=("customer", customer.id),
        changes={"name": body.name, "contacts": len(body.contacts), "location": body.location is not None},
    )  # fmt: skip
    return customer


def create_customer(ctx: TenantContext, body: CustomerIn) -> Customer:
    phones = [normalise_phone(ctx, c.phone) for c in body.contacts if c.phone]
    if not body.confirm_similar and (similar := find_similar(ctx, body.name, body.town, phones)):
        raise Conflict(
            "A similar customer already exists",
            code="similar_customer",
            extra={"similar": [s.model_dump(mode="json") for s in similar]},
        )
    return insert_customer(ctx, body)


def update_customer(ctx: TenantContext, customer_id: UUID, body: CustomerPatch) -> Customer:
    customer = get_customer(ctx, customer_id, lock=True)
    if customer.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    if customer.merged_into_id:
        raise Conflict("This customer was merged into another one", code="customer_merged")
    values = body.model_dump(exclude_unset=True, exclude={"version", "location"})
    if "branch_id" in values:
        _check_branch(ctx, body.branch_id)
    diff = apply_changes(customer, values)
    if "location" in body.model_fields_set:
        _set_location(customer, body.location)
        diff["location"] = ["changed", "stored" if body.location else "removed"]
    customer.version += 1
    ctx.db.flush()
    ctx.db.refresh(customer)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "customer.updated", target=("customer", customer.id),
        changes={k: [str(x) if isinstance(x, UUID) else x for x in v] for k, v in diff.items()},
    )  # fmt: skip
    return customer


def set_contacts(ctx: TenantContext, customer_id: UUID, contacts: Sequence[ContactIn]) -> Customer:
    customer = get_customer(ctx, customer_id, lock=True)
    ctx.db.execute(
        delete(Contact).where(Contact.tenant_id == ctx.tenant_id, Contact.customer_id == customer_id)
    )
    _write_contacts(ctx, customer_id, contacts)
    ctx.db.flush()
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "customer.contacts_changed", target=("customer", customer_id),
        changes={"contacts": len(contacts)},
    )  # fmt: skip
    return customer


def to_out(ctx: TenantContext, customers: Sequence[Customer]) -> list[CustomerOut]:
    """Contacts are included only for people who work with customers, not for everyone who may read them."""
    show = ctx.grants.has("customer:update")
    contacts: dict[UUID, list[ContactOut]] = {c.id: [] for c in customers}
    if show:
        for c in ctx.db.execute(
            select(Contact)
            .where(Contact.tenant_id == ctx.tenant_id, Contact.customer_id.in_(contacts))
            .order_by(Contact.created_at, Contact.id)
        ).scalars():
            contacts[c.customer_id].append(ContactOut.model_validate(c, from_attributes=True))
    return [
        CustomerOut(
            id=c.id, name=c.name, business_type=c.business_type, town=c.town, area=c.area, landmark=c.landmark,
            branch_id=c.branch_id, status=c.status, latitude=None if ctx.support else c.latitude,
            longitude=None if ctx.support else c.longitude,
            location_is_approximate=c.location_coarsened_at is not None, last_activity_at=c.last_activity_at,
            created_at=c.created_at, version=c.version, contacts=contacts[c.id] if show else None,
        )
        for c in customers
    ]  # fmt: skip


# --- Assignments ----------------------------------------------------------------------------------------


def assign(ctx: TenantContext, body: CustomerAssignmentIn) -> UUID:
    member = ctx.db.execute(
        select(Membership).where(Membership.tenant_id == ctx.tenant_id, Membership.id == body.membership_id)
    ).scalar_one_or_none()
    if member is None or member.status != "active":
        raise NotFound("Member not found")
    if not compute_grants(ctx.db, ctx.tenant_id, member.id).has("customer:read_own"):
        raise Conflict("This person's role does not work with customers", code="role_cannot_be_assigned")
    if body.customer_id:
        get_customer(ctx, body.customer_id)
    exists = select(Assignment.id).where(
        Assignment.tenant_id == ctx.tenant_id,
        Assignment.membership_id == body.membership_id,
        Assignment.ended_at.is_(None),
        Assignment.customer_id == body.customer_id
        if body.customer_id
        else func.lower(Assignment.town) == str(body.town).lower(),
    )
    if ctx.db.execute(exists).first():
        raise Conflict("Already assigned to this person", code="already_assigned")
    row = Assignment(id=uuid4(), tenant_id=ctx.tenant_id, assigned_by=ctx.user_id, **body.model_dump())
    ctx.db.add(row)
    ctx.db.flush()
    changes: dict[str, Any] = body.model_dump(mode="json", exclude_none=True)
    audit.record(
        ctx.db,
        ctx.tenant_id,
        ctx.user_id,
        "assignment.created",
        target=("assignment", row.id),
        changes=changes,
    )
    return row.id


def end_assignment(ctx: TenantContext, assignment_id: UUID) -> None:
    row = ctx.db.execute(
        select(Assignment)
        .where(Assignment.tenant_id == ctx.tenant_id, Assignment.id == assignment_id)
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Assignment not found")
    if row.ended_at:
        raise Conflict("This assignment has already ended", code="invalid_transition")
    row.ended_at = _now()
    audit.record(ctx.db, ctx.tenant_id, ctx.user_id, "assignment.ended", target=("assignment", row.id))


# --- Follow-ups -----------------------------------------------------------------------------------------


def add_follow_up(ctx: TenantContext, body: FollowUpIn, survey_id: UUID | None = None) -> UUID:
    get_customer(ctx, body.customer_id)
    row = FollowUp(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        membership_id=ctx.membership_id,
        survey_id=survey_id,
        **body.model_dump(),
    )
    ctx.db.add(row)
    ctx.db.flush()
    return row.id


def finish_follow_up(ctx: TenantContext, follow_up_id: UUID, outcome: str) -> None:
    row = ctx.db.execute(
        select(FollowUp)
        .where(
            FollowUp.tenant_id == ctx.tenant_id,
            FollowUp.id == follow_up_id,
            FollowUp.membership_id == ctx.membership_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Follow-up not found")
    if row.done_at:
        raise Conflict("This follow-up is already done", code="invalid_transition")
    row.done_at, row.outcome = _now(), outcome
