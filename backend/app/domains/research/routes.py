from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Response
from sqlalchemy import case, func, select
from sqlalchemy.orm import aliased

from app.api.deps import require
from app.core.pagination import Page, PageParams, fetch_page, page_params, paginate
from app.domains.access.models import Membership
from app.domains.catalogue.models import Category, Product, Unit, UnitConversion, Variant
from app.domains.customers import service as customers
from app.domains.customers.models import Customer, FollowUp
from app.domains.identity.models import User
from app.domains.privacy import requests as privacy_requests
from app.domains.research import service
from app.domains.research.models import ApprovalEvent, Attachment, Observation, Survey
from app.domains.research.schemas import (
    ApproveIn,
    FieldCategory,
    FieldCustomer,
    FieldData,
    FieldNotice,
    FieldUnit,
    FieldVariant,
    MarketerActivity,
    ObservationOut,
    PhotoOut,
    PriceRow,
    PriceSummary,
    RejectIn,
    ReviewEventOut,
    SubmitOut,
    SurveyDetail,
    SurveyOut,
    SurveySubmit,
)
from app.security.authz import TenantContext

router = APIRouter(tags=["research"])
Read = Annotated[TenantContext, require("survey:read_own", "survey:read_all")]
ReadAll = Annotated[TenantContext, require("survey:read_all")]
Create = Annotated[TenantContext, require("survey:create")]
Approve = Annotated[TenantContext, require("survey:approve")]
Paging = Annotated[PageParams, Depends(page_params)]
FIELD_LIMIT = 2000

_PRODUCTS = (
    select(func.count())
    .where(
        Observation.tenant_id == Survey.tenant_id,
        Observation.survey_id == Survey.id,
        Observation.superseded_at.is_(None),
    )
    .correlate(Survey)
    .scalar_subquery()
)


def _surveys(ctx: TenantContext) -> Any:
    return (
        select(Survey, Customer.name, Customer.town, User.full_name, _PRODUCTS)
        .join(Customer, (Customer.tenant_id == Survey.tenant_id) & (Customer.id == Survey.customer_id))
        .join(
            Membership, (Membership.tenant_id == Survey.tenant_id) & (Membership.id == Survey.membership_id)
        )
        .join(User, User.id == Membership.user_id)
        .where(Survey.tenant_id == ctx.tenant_id, service.visible(ctx))
    )


def _survey(ctx: TenantContext, row: Any) -> dict[str, Any]:
    s, customer_name, town, marketer, count = row
    return {
        "id": s.id, "customer_id": s.customer_id, "customer_name": customer_name, "town": town,
        "marketer_name": marketer, "is_mine": s.membership_id == ctx.membership_id, "status": s.status,
        "revision": s.revision, "flags": s.flags, "visited_at": s.visited_at, "submitted_at": s.submitted_at,
        "created_at": s.created_at, "rejection_reason": s.rejection_reason, "product_count": count,
    }  # fmt: skip


def _observations() -> Any:
    return (
        select(Observation, Category.name, Product.name, Variant.name)
        .join(
            Category, (Category.tenant_id == Observation.tenant_id) & (Category.id == Observation.category_id)
        )
        .outerjoin(
            Variant, (Variant.tenant_id == Observation.tenant_id) & (Variant.id == Observation.variant_id)
        )
        .outerjoin(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
    )


def _observation(row: Any) -> ObservationOut:
    o, category_name, product, variant = row[:4]
    values = {f: getattr(o, f) for f in ObservationOut.model_fields if f not in ("category_name", "product")}
    label = f"{product}, {variant}" if product else o.product_text
    return ObservationOut(category_name=category_name, product=label, **values)


@router.get("/surveys")
def list_surveys(
    ctx: Read,
    page: Paging,
    status: Literal["submitted", "approved", "rejected"] | None = None,
    mine: bool = False,
    flagged: bool = False,
    customer_id: UUID | None = None,
    membership_id: UUID | None = None,
) -> Page[SurveyOut]:
    stmt = _surveys(ctx)
    if status:
        stmt = stmt.where(Survey.status == status)
    if mine:
        stmt = stmt.where(Survey.membership_id == ctx.membership_id)
    if flagged:
        stmt = stmt.where(Survey.flags != [])
    if customer_id:
        stmt = stmt.where(Survey.customer_id == customer_id)
    if membership_id:
        stmt = stmt.where(Survey.membership_id == membership_id)
    return paginate(ctx.db, stmt, Survey, page, lambda r: SurveyOut(**_survey(ctx, r)))


def _detail(ctx: TenantContext, survey_id: UUID) -> SurveyDetail:
    survey = service.get_survey(ctx, survey_id)
    row = ctx.db.execute(_surveys(ctx).where(Survey.id == survey_id)).one()
    observations = ctx.db.execute(
        _observations()
        .where(
            Observation.tenant_id == ctx.tenant_id,
            Observation.survey_id == survey_id,
            Observation.superseded_at.is_(None),
        )
        .order_by(Observation.created_at, Observation.id)
    )
    photos = ctx.db.execute(
        select(Attachment)
        .where(Attachment.tenant_id == ctx.tenant_id, Attachment.survey_id == survey_id)
        .order_by(Attachment.created_at, Attachment.id)
    ).scalars()
    actor = aliased(User)
    history = ctx.db.execute(
        select(ApprovalEvent, actor.full_name)
        .outerjoin(actor, actor.id == ApprovalEvent.actor_user_id)
        .where(ApprovalEvent.tenant_id == ctx.tenant_id, ApprovalEvent.survey_id == survey_id)
        .order_by(ApprovalEvent.created_at, ApprovalEvent.id)
    )
    return SurveyDetail(
        **_survey(ctx, row),
        notes=survey.notes,
        observations=[_observation(o) for o in observations],
        photos=[_photo(p) for p in photos],
        history=[
            ReviewEventOut(
                revision=e.revision, from_status=e.from_status, to_status=e.to_status, actor_name=name,
                reason=e.reason, created_at=e.created_at,
            )
            for e, name in history
        ],
    )  # fmt: skip


@router.get("/surveys/{survey_id}")
def get_survey(survey_id: UUID, ctx: Read) -> SurveyDetail:
    return _detail(ctx, survey_id)


@router.post("/surveys/submit")
def submit_survey(body: SurveySubmit, ctx: Create) -> SubmitOut:
    """Safe to repeat: the ID and revision chosen by the device identify the submission."""
    return service.submit(ctx, body)


@router.post("/surveys/{survey_id}/approve")
def approve_survey(survey_id: UUID, body: ApproveIn, ctx: Approve) -> SurveyDetail:
    service.review(ctx, survey_id, body.revision, reason=None)
    return _detail(ctx, survey_id)


@router.post("/surveys/{survey_id}/reject")
def reject_survey(survey_id: UUID, body: RejectIn, ctx: Approve) -> SurveyDetail:
    service.review(ctx, survey_id, body.revision, reason=body.reason)
    return _detail(ctx, survey_id)


# --- Photos ---


def _photo(p: Attachment) -> PhotoOut:
    return PhotoOut(id=p.id, width=p.width, height=p.height, byte_size=p.byte_size, created_at=p.created_at)


Image = Annotated[bytes, Body(media_type="application/octet-stream", description="JPEG, PNG or WebP")]


@router.put("/surveys/{survey_id}/photos/{photo_id}")
def put_photo(survey_id: UUID, photo_id: UUID, body: Image, ctx: Create) -> PhotoOut:
    """Safe to repeat with the same ID and file. The image is re-encoded, which removes its metadata."""
    return _photo(service.add_photo(ctx, survey_id, photo_id, body))


@router.delete("/surveys/{survey_id}/photos/{photo_id}", status_code=204)
def delete_photo(survey_id: UUID, photo_id: UUID, ctx: Create) -> None:
    service.remove_own_photo(ctx, survey_id, photo_id)


@router.get("/photos/{photo_id}", response_class=Response, responses={200: {"content": {"image/jpeg": {}}}})
def get_photo(photo_id: UUID, ctx: Read, size: Literal["full", "thumbnail"] = "full") -> Response:
    """Authorised on every request. There is no link that works without a session."""
    return Response(
        service.read_photo(ctx, photo_id, thumbnail=size == "thumbnail"),
        media_type="image/jpeg",
        headers={"Content-Disposition": "inline"},
    )


# --- Prices ---


def _approved(ctx: TenantContext, stmt: Any) -> Any:
    """Only approved and current figures count in analysis."""
    return (
        stmt.join(Survey, (Survey.tenant_id == Observation.tenant_id) & (Survey.id == Observation.survey_id))
        .join(Customer, (Customer.tenant_id == Survey.tenant_id) & (Customer.id == Survey.customer_id))
        .where(
            Observation.tenant_id == ctx.tenant_id,
            Observation.superseded_at.is_(None),
            Survey.status == "approved",
            service.visible(ctx),
        )
    )


@router.get("/prices")
def list_prices(
    ctx: ReadAll, page: Paging, variant_id: UUID | None = None, category_id: UUID | None = None
) -> Page[PriceRow]:
    stmt = _approved(ctx, _observations().add_columns(Survey.id, Customer.town, Survey.visited_at))
    if variant_id:
        stmt = stmt.where(Observation.variant_id == variant_id)
    if category_id:
        stmt = stmt.where(Observation.category_id == category_id)
    rows, cursor = fetch_page(ctx.db, stmt, Observation, page)
    return Page(
        items=[
            PriceRow(observation=_observation(r), survey_id=r[4], town=r[5], visited_at=r[6]) for r in rows
        ],
        next_cursor=cursor,
    )


@router.get("/prices/summary")
def summarise_prices(
    ctx: ReadAll, variant_id: Annotated[UUID, Query()], days: Annotated[int, Query(ge=1, le=1100)] = 180
) -> list[PriceSummary]:
    """Visits of the last `days` days."""
    since = datetime.now(UTC) - timedelta(days=days)
    price = Observation.normal_buying_price
    group = (
        Observation.price_level,
        Observation.tax_basis,
        Observation.base_unit_code,
        Observation.base_currency,
    )
    stmt = _approved(
        ctx,
        select(
            *group,
            func.count(),
            func.count(Survey.customer_id.distinct()),
            func.count(price),
            func.min(price),
            func.percentile_disc(0.5).within_group(price),
            func.max(price),
            func.max(Survey.visited_at),
        ).select_from(Observation),
    )
    stmt = stmt.where(Observation.variant_id == variant_id, Survey.visited_at >= since)
    rows = ctx.db.execute(stmt.group_by(*group).order_by(*group))
    fields = list(PriceSummary.model_fields)
    order = ("price_level", "tax_basis", "base_unit_code", "currency", *fields[4:])
    return [PriceSummary(**dict(zip(order, r, strict=True))) for r in rows]


# --- Supervision ---


@router.get("/research/marketers")
def marketer_activity(ctx: ReadAll, days: Annotated[int, Query(ge=1, le=365)] = 30) -> list[MarketerActivity]:
    """Counts of submitted work. Positions and movements of marketers are never recorded."""
    since = datetime.now(UTC) - timedelta(days=days)
    surveys = (
        select(
            Survey.membership_id,
            func.count().label("submitted"),
            func.count(case((Survey.status == "approved", 1))).label("approved"),
            func.count(case((Survey.status == "rejected", 1))).label("rejected"),
            func.count(case((Survey.flags != [], 1))).label("flagged"),
            func.max(Survey.submitted_at).label("last"),
        )
        .where(Survey.tenant_id == ctx.tenant_id, Survey.submitted_at >= since, service.visible(ctx))
        .group_by(Survey.membership_id)
        .subquery()
    )
    follow_ups = (
        select(
            FollowUp.membership_id,
            func.count().label("open"),
            func.count(case((FollowUp.due_on < func.current_date(), 1))).label("overdue"),
        )
        .where(FollowUp.tenant_id == ctx.tenant_id, FollowUp.done_at.is_(None))
        .group_by(FollowUp.membership_id)
        .subquery()
    )
    rows = ctx.db.execute(
        select(
            Membership.id, User.full_name, surveys.c.submitted, surveys.c.approved, surveys.c.rejected,
            surveys.c.flagged, func.coalesce(follow_ups.c.open, 0), func.coalesce(follow_ups.c.overdue, 0),
            surveys.c.last,
        )
        .join(User, User.id == Membership.user_id)
        .join(surveys, surveys.c.membership_id == Membership.id)
        .outerjoin(follow_ups, follow_ups.c.membership_id == Membership.id)
        .where(Membership.tenant_id == ctx.tenant_id)
        .order_by(surveys.c.last.desc())
    )  # fmt: skip
    return [MarketerActivity(**dict(zip(MarketerActivity.model_fields, r, strict=True))) for r in rows]


# --- Offline ---


@router.get("/field-data")
def field_data(ctx: Create) -> FieldData:
    db, tenant = ctx.db, ctx.tenant_id
    found = db.execute(
        select(Customer.id, Customer.name, Customer.town, Customer.area)
        .where(Customer.tenant_id == tenant, Customer.status != "archived", customers.visible(ctx))
        .order_by(Customer.last_activity_at.desc(), Customer.id)
        .limit(FIELD_LIMIT + 1)
    ).all()
    variants = db.execute(
        select(Variant, Product.name, Product.category_id)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(Variant.tenant_id == tenant, Variant.is_active, Product.is_active)
        .order_by(func.lower(Product.name), func.lower(Variant.name), Variant.id)
        .limit(FIELD_LIMIT + 1)
    ).all()
    packs: dict[UUID, list[str]] = {}
    for variant_id, code in db.execute(
        select(UnitConversion.variant_id, UnitConversion.unit_code).where(UnitConversion.tenant_id == tenant)
    ):
        packs.setdefault(variant_id, []).append(code)
    categories = db.execute(
        select(Category.id, Category.name)
        .where(Category.tenant_id == tenant, Category.is_active)
        .order_by(func.lower(Category.name))
    )
    return FieldData(
        generated_at=datetime.now(UTC),
        base_currency=ctx.tenant.base_currency,
        customers=[FieldCustomer(id=i, name=n, town=t, area=a) for i, n, t, a in found[:FIELD_LIMIT]],
        customers_truncated=len(found) > FIELD_LIMIT,
        categories=[FieldCategory(id=i, name=n) for i, n in categories],
        variants=[
            FieldVariant(
                id=v.id, category_id=category_id, label=f"{product}, {v.name}", base_unit_code=v.base_unit_code,
                units=[v.base_unit_code, *sorted(packs.get(v.id, []))],
            )
            for v, product, category_id in variants[:FIELD_LIMIT]
        ],
        variants_truncated=len(variants) > FIELD_LIMIT,
        units=[FieldUnit(code=c, name=n) for c, n in db.execute(select(Unit.code, Unit.name).order_by(Unit.name))],
        notices=[FieldNotice(language=x.language, text=x.text) for x in privacy_requests.current_notices(ctx)],
    )  # fmt: skip
