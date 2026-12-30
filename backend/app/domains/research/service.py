"""Surveys: submission, normalisation, checks, review and photos."""

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import ColumnElement, delete, false, func, or_, select, text, true, update
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import Conflict, NotFound, PermissionDenied, Unprocessable
from app.domains.audit import service as audit
from app.domains.catalogue import service as catalogue
from app.domains.catalogue.models import Category, Product, Unit, Variant
from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.customers.schemas import FollowUpIn
from app.domains.research import images
from app.domains.research.models import ApprovalEvent, Attachment, AttachmentBlob, Observation, Survey
from app.domains.research.schemas import ObservationIn, SubmitOut, SurveySubmit
from app.domains.tenancy.models import Subscription, UsageCounter
from app.security.authz import TenantContext

PHOTOS_PER_SURVEY = 6
PHOTO_USAGE = "photo_bytes"
REPEAT_WINDOW = timedelta(days=7)
OUTLIER_MINIMUM = 3
OUTLIER_SAMPLE = 500
OUTLIER_FACTOR = 2
_SIX = Decimal("0.000001")


def _now() -> datetime:
    return datetime.now(UTC)


def visible(ctx: TenantContext) -> ColumnElement[bool]:
    branches = ctx.grants.branch_filter("survey:read_all")
    if branches is None:
        return true()
    allowed: list[ColumnElement[bool]] = [false()]
    if branches:
        allowed.append(Survey.branch_id.in_(branches))
    if ctx.grants.has("survey:read_own"):
        allowed.append(Survey.membership_id == ctx.membership_id)
    return or_(*allowed)


def get_survey(ctx: TenantContext, survey_id: UUID, *, lock: bool = False) -> Survey:
    stmt = select(Survey).where(Survey.tenant_id == ctx.tenant_id, Survey.id == survey_id, visible(ctx))
    survey = ctx.db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
    if survey is None:
        raise NotFound("Survey not found", code="survey_not_found")
    return survey


# --- Submission -----------------------------------------------------------------------------------------


def content_hash(body: SurveySubmit) -> str:
    data = body.model_dump(mode="json", exclude={"source"})
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def submit(ctx: TenantContext, body: SurveySubmit) -> SubmitOut:
    """Accept a survey exactly once, however often a device sends it."""
    if body.tenant_id != ctx.tenant_id:
        raise Conflict("This survey belongs to another organisation", code="wrong_tenant")
    if body.user_id != ctx.user_id:
        raise Conflict("This survey was recorded by someone else", code="wrong_user")
    # Two copies sent at the same moment: the second waits here, then sees the first.
    ctx.db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:id, 0))"), {"id": str(body.id)})
    digest = content_hash(body)
    survey = ctx.db.execute(
        select(Survey).where(Survey.tenant_id == ctx.tenant_id, Survey.id == body.id).with_for_update()
    ).scalar_one_or_none()
    if survey is not None:
        if survey.membership_id != ctx.membership_id:
            raise NotFound("Survey not found", code="survey_not_found")
        if survey.revision == body.revision and survey.content_hash == digest:
            return _submitted(survey, accepted_now=False)
        if survey.status != "rejected" or body.revision != survey.revision + 1:
            raise Conflict(
                "The survey on the server has moved on. Reload it before changing it",
                code="revision_conflict",
            )
    elif body.revision != 1:
        raise Conflict("This survey is not known to the server", code="revision_conflict")

    flags: set[str] = set()
    customer = _customer(ctx, body, flags)
    before = survey.status if survey else None
    if survey is None:
        survey = Survey(id=body.id, tenant_id=ctx.tenant_id, membership_id=ctx.membership_id)
        ctx.db.add(survey)
    elif survey.customer_id != customer.id:
        raise Conflict("A correction cannot change the customer", code="customer_fixed")
    survey.customer_id = customer.id
    survey.branch_id = customer.branch_id
    survey.status = "submitted"
    survey.revision = body.revision
    survey.content_hash = digest
    survey.visited_at = body.visited_at
    survey.notes = body.notes
    survey.source = body.source
    survey.schema_version = body.schema_version
    survey.submitted_at = _now()
    survey.reviewed_at = survey.reviewed_by = survey.rejection_reason = None
    ctx.db.flush()

    # A correction keeps the earlier figures and marks them as superseded.
    ctx.db.execute(
        update(Observation)
        .where(
            Observation.tenant_id == ctx.tenant_id,
            Observation.survey_id == survey.id,
            Observation.superseded_at.is_(None),
        )
        .values(superseded_at=func.now())
        .execution_options(synchronize_session=False)
    )
    for item in body.observations:
        ctx.db.add(_observation(ctx, survey, item, flags))
    survey.flags = sorted(flags)
    customer.last_activity_at = max(customer.last_activity_at, body.visited_at)
    ctx.db.flush()
    if body.follow_up and before is None:
        request = FollowUpIn(customer_id=customer.id, **body.follow_up.model_dump())
        customers.add_follow_up(ctx, request, survey.id)
    _event(ctx, survey, before, None)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "survey.submitted", target=("survey", survey.id),
        changes={"revision": survey.revision, "products": len(body.observations), "flags": survey.flags},
    )  # fmt: skip
    return _submitted(survey, accepted_now=True)


def _submitted(survey: Survey, *, accepted_now: bool) -> SubmitOut:
    return SubmitOut(
        id=survey.id, status=survey.status, revision=survey.revision, flags=survey.flags,
        customer_id=survey.customer_id, accepted_now=accepted_now,
    )  # fmt: skip


def _customer(ctx: TenantContext, body: SurveySubmit, flags: set[str]) -> Customer:
    if body.customer_id:
        return customers.get_customer(ctx, body.customer_id, lock=True)
    new = body.new_customer
    if new is None:
        raise Unprocessable("Choose a customer", code="customer_required")
    # A repeated or corrected survey refers to the customer that its first submission created.
    known = ctx.db.execute(
        select(Customer)
        .where(
            Customer.tenant_id == ctx.tenant_id,
            Customer.id == new.id,
            Customer.created_by == ctx.membership_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if known is not None:
        return known
    ctx.check("customer:create")
    # Offline there was nobody to ask whether it is the same business, so the reviewer decides.
    phones = [customers.normalise_phone(ctx, c.phone) for c in new.contacts if c.phone]
    if customers.find_similar(ctx, new.name, new.town, phones):
        flags.add("similar_customer")
    return customers.insert_customer(ctx, new, new.id)


def _observation(ctx: TenantContext, survey: Survey, item: ObservationIn, flags: set[str]) -> Observation:
    variant: Variant | None = None
    if item.variant_id:
        row = ctx.db.execute(
            select(Variant, Product.category_id)
            .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
            .where(Variant.tenant_id == ctx.tenant_id, Variant.id == item.variant_id)
        ).one_or_none()
        if row is None or row[1] != item.category_id:
            raise Unprocessable("Product not found", code="unknown_product")
        variant = row[0]
    elif not ctx.db.execute(
        select(Category.id).where(Category.tenant_id == ctx.tenant_id, Category.id == item.category_id)
    ).first():
        raise Unprocessable("Category not found", code="unknown_category")
    base_unit, size = _pack_size(ctx, variant, item, flags)
    base_currency = ctx.tenant.base_currency
    rate = catalogue.rate_on(ctx.db, ctx.tenant_id, item.currency, base_currency, survey.visited_at.date())
    if rate is None:
        flags.add("no_exchange_rate")

    def per_unit(price: Decimal | None) -> Decimal | None:
        if price is None or rate is None:
            return None
        return (price * rate / size).quantize(_SIX, ROUND_HALF_UP)

    row_out = Observation(
        tenant_id=ctx.tenant_id,
        survey_id=survey.id,
        revision=survey.revision,
        units_per_pack=size,
        base_unit_code=base_unit,
        base_currency=base_currency,
        exchange_rate=rate,
        normal_buying_price=per_unit(item.buying_price),
        normal_selling_price=per_unit(item.selling_price),
        normal_target_price=per_unit(item.target_price),
        **item.model_dump(exclude={"units_per_pack", "base_unit_code"}),
    )
    if (
        item.buying_price is not None
        and item.selling_price is not None
        and item.selling_price < item.buying_price
    ):
        flags.add("selling_below_buying")
    if variant is not None:
        _compare(ctx, survey, row_out, flags)
    return row_out


def _pack_size(
    ctx: TenantContext, variant: Variant | None, item: ObservationIn, flags: set[str]
) -> tuple[str, Decimal]:
    units = set(ctx.db.execute(select(Unit.code)).scalars())
    if {item.unit_code, item.base_unit_code or item.unit_code} - units:
        raise Unprocessable("Unknown unit", code="unknown_unit")
    base = variant.base_unit_code if variant else str(item.base_unit_code)
    if item.unit_code == base:
        return base, Decimal(1)
    known = catalogue.units_in(ctx.db, ctx.tenant_id, variant, item.unit_code) if variant else None
    if item.units_per_pack is None:
        if known is None:
            raise catalogue.PackSizeRequired(f"How many {base} does one {item.unit_code} hold?")
        return base, known
    if known is not None and known != item.units_per_pack:
        flags.add("pack_size_differs")  # What was seen in the shop counts, but the reviewer should know.
    return base, item.units_per_pack


def _compare(ctx: TenantContext, survey: Survey, new: Observation, flags: set[str]) -> None:
    """Point out repeats and unusual prices. These are hints for the reviewer and change nothing."""
    repeat = (
        select(Observation.id)
        .join(Survey, (Survey.tenant_id == Observation.tenant_id) & (Survey.id == Observation.survey_id))
        .where(
            Observation.tenant_id == ctx.tenant_id,
            Observation.variant_id == new.variant_id,
            Observation.price_level == new.price_level,
            Observation.superseded_at.is_(None),
            Survey.customer_id == survey.customer_id,
            Survey.id != survey.id,
            Survey.status != "rejected",
            Survey.visited_at > survey.visited_at - REPEAT_WINDOW,
        )
    )
    if ctx.db.execute(repeat.limit(1)).first():
        flags.add("repeat_observation")
    for column, value in (
        (Observation.normal_buying_price, new.normal_buying_price),
        (Observation.normal_selling_price, new.normal_selling_price),
    ):
        if value is None:
            continue
        # The latest prices are the relevant ones, and a fixed number keeps submission fast however much there is.
        recent = (
            select(column.label("price"))
            .join(Survey, (Survey.tenant_id == Observation.tenant_id) & (Survey.id == Observation.survey_id))
            .where(
                Observation.tenant_id == ctx.tenant_id,
                Observation.variant_id == new.variant_id,
                Observation.tax_basis == new.tax_basis,
                Observation.price_level == new.price_level,
                Observation.base_currency == new.base_currency,
                Observation.superseded_at.is_(None),
                Survey.status == "approved",
                column.is_not(None),
            )
            .order_by(Observation.created_at.desc())
            .limit(OUTLIER_SAMPLE)
            .subquery()
        )
        count, median = ctx.db.execute(
            select(func.count(), func.percentile_disc(0.5).within_group(recent.c.price))
        ).one()
        if count >= OUTLIER_MINIMUM and not median / OUTLIER_FACTOR <= value <= median * OUTLIER_FACTOR:
            flags.add("unusual_price")


def _event(ctx: TenantContext, survey: Survey, before: str | None, reason: str | None) -> None:
    ctx.db.add(
        ApprovalEvent(
            tenant_id=ctx.tenant_id,
            survey_id=survey.id,
            revision=survey.revision,
            from_status=before,
            to_status=survey.status,
            actor_user_id=ctx.user_id,
            reason=reason,
        )
    )
    ctx.db.flush()


# --- Review ---------------------------------------------------------------------------------------------


def review(ctx: TenantContext, survey_id: UUID, revision: int, *, reason: str | None) -> None:
    """Approve, or reject with a reason."""
    survey = get_survey(ctx, survey_id, lock=True)
    ctx.check("survey:approve", survey.branch_id)
    if survey.membership_id == ctx.membership_id:
        raise PermissionDenied(
            "Someone else has to review your survey", code="self_approval", permission="survey:approve"
        )
    if survey.status != "submitted":
        raise Conflict(f"This survey is already {survey.status}", code="invalid_transition")
    if survey.revision != revision:
        raise Conflict("The survey was corrected meanwhile. Reload it", code="revision_conflict")
    survey.status = "rejected" if reason else "approved"
    survey.reviewed_at, survey.reviewed_by, survey.rejection_reason = _now(), ctx.user_id, reason
    ctx.db.flush()
    _event(ctx, survey, "submitted", reason)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, f"survey.{survey.status}", target=("survey", survey.id), reason=reason,
        changes={"revision": revision},
    )  # fmt: skip


# --- Photos ---------------------------------------------------------------------------------------------


def change_usage(ctx: TenantContext, delta: int) -> int:
    """Add to the tenant's photo usage and return the total. Locks the counter row until commit."""
    stmt = insert(UsageCounter).values(tenant_id=ctx.tenant_id, metric=PHOTO_USAGE, value=max(delta, 0))
    return ctx.db.execute(
        stmt.on_conflict_do_update(
            index_elements=["tenant_id", "metric"],
            set_={"value": func.greatest(UsageCounter.value + delta, 0), "updated_at": func.now()},
        ).returning(UsageCounter.value)
    ).scalar_one()


def add_photo(ctx: TenantContext, survey_id: UUID, photo_id: UUID, raw: bytes) -> Attachment:
    survey = get_survey(ctx, survey_id, lock=True)
    if survey.membership_id != ctx.membership_id:
        raise NotFound("Survey not found", code="survey_not_found")
    digest = hashlib.sha256(raw).hexdigest()
    existing = ctx.db.get(Attachment, photo_id)
    if existing is not None:
        if existing.survey_id == survey_id and existing.source_sha256 == digest:
            return existing
        raise Conflict("This photo ID was already used", code="photo_conflict")
    if survey.status == "approved":
        raise Conflict("An approved survey cannot be changed", code="invalid_transition")
    count = ctx.db.execute(
        select(func.count()).where(Attachment.tenant_id == ctx.tenant_id, Attachment.survey_id == survey_id)
    ).scalar_one()
    if count >= PHOTOS_PER_SURVEY:
        raise Conflict(f"A survey can have at most {PHOTOS_PER_SURVEY} photos", code="too_many_photos")
    photo = images.clean(raw)
    size = len(photo.content) + len(photo.thumbnail)
    quota = ctx.db.execute(
        select(Subscription.photo_quota_mb).where(Subscription.tenant_id == ctx.tenant_id)
    ).scalar_one()
    if change_usage(ctx, size) > quota * 1024 * 1024:
        raise Conflict("The photo storage of this plan is full", code="photo_quota_reached")
    row = Attachment(
        id=photo_id, tenant_id=ctx.tenant_id, survey_id=survey_id, uploaded_by=ctx.user_id,
        source_sha256=digest, byte_size=size, width=photo.width, height=photo.height,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    ctx.db.add(
        AttachmentBlob(
            tenant_id=ctx.tenant_id, attachment_id=photo_id, content=photo.content, thumbnail=photo.thumbnail
        )
    )
    ctx.db.flush()
    ctx.db.refresh(row)
    audit.record(ctx.db, ctx.tenant_id, ctx.user_id, "photo.added", target=("survey", survey_id))
    return row


def read_photo(ctx: TenantContext, photo_id: UUID, *, thumbnail: bool) -> bytes:
    """Whoever may see the survey may see its photos."""
    column = AttachmentBlob.thumbnail if thumbnail else AttachmentBlob.content
    data = ctx.db.execute(
        select(column)
        .join(
            Attachment,
            (Attachment.tenant_id == AttachmentBlob.tenant_id)
            & (Attachment.id == AttachmentBlob.attachment_id),
        )
        .join(Survey, (Survey.tenant_id == Attachment.tenant_id) & (Survey.id == Attachment.survey_id))
        .where(
            AttachmentBlob.tenant_id == ctx.tenant_id, AttachmentBlob.attachment_id == photo_id, visible(ctx)
        )
    ).scalar_one_or_none()
    if data is None:
        raise NotFound("Photo not found")
    return bytes(data)


def remove_photos(ctx: TenantContext, ids: Sequence[UUID]) -> int:
    rows = ctx.db.execute(
        delete(Attachment)
        .where(Attachment.tenant_id == ctx.tenant_id, Attachment.id.in_(ids))
        .returning(Attachment.byte_size)
    ).scalars().all()  # fmt: skip
    if rows:
        change_usage(ctx, -sum(rows))
    return len(rows)


def remove_own_photo(ctx: TenantContext, survey_id: UUID, photo_id: UUID) -> None:
    survey = get_survey(ctx, survey_id, lock=True)
    owned = ctx.db.execute(
        select(Attachment.id).where(
            Attachment.tenant_id == ctx.tenant_id,
            Attachment.id == photo_id,
            Attachment.survey_id == survey_id,
        )
    ).first()
    if survey.membership_id != ctx.membership_id or not owned:
        raise NotFound("Photo not found")
    if survey.status == "approved":
        raise Conflict("An approved survey cannot be changed", code="invalid_transition")
    remove_photos(ctx, [photo_id])
    audit.record(ctx.db, ctx.tenant_id, ctx.user_id, "photo.removed", target=("survey", survey_id))
