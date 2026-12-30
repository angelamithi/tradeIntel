from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.api.deps import require
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.access.schemas import ReasonIn
from app.domains.privacy import requests, service
from app.domains.privacy.models import PrivacyRequest, ProcessingActivity
from app.domains.privacy.requests import (
    ActivityIn,
    ActivityOut,
    ActivityPut,
    CloseRequestIn,
    FindIn,
    Found,
    NoticeIn,
    PrivacyNoticeOut,
    PrivacyRequestIn,
    PrivacyRequestOut,
)
from app.domains.privacy.service import RetentionIn
from app.security.authz import TenantContext

router = APIRouter(prefix="/privacy", tags=["privacy"])
Manage = Annotated[TenantContext, require("privacy:manage")]


@router.get("/retention")
def get_retention(ctx: Manage) -> RetentionIn:
    return service.get_policy(ctx.db, ctx.tenant_id)


@router.put("/retention")
def set_retention(body: RetentionIn, ctx: Manage) -> RetentionIn:
    return service.set_policy(ctx, body)


@router.post("/customers/{customer_id}/erase-people")
def erase_people(customer_id: UUID, body: ReasonIn, ctx: Manage) -> dict[str, int]:
    return {"contacts": service.erase_people(ctx, customer_id, body.reason)}


Paging = Annotated[PageParams, Depends(page_params)]


def _request(ctx: TenantContext, request_id: UUID) -> PrivacyRequestOut:
    stmt = requests.requests(ctx).where(PrivacyRequest.id == request_id)
    return requests.request_out(ctx, ctx.db.execute(stmt.execution_options(populate_existing=True)).one())


@router.get("/requests")
def list_privacy_requests(ctx: Manage, page: Paging, open_only: bool = False) -> Page[PrivacyRequestOut]:
    stmt = requests.requests(ctx)
    if open_only:
        stmt = stmt.where(PrivacyRequest.status == "open")
    return paginate(ctx.db, stmt, PrivacyRequest, page, lambda r: requests.request_out(ctx, r))


@router.post("/requests", status_code=201)
def create_privacy_request(body: PrivacyRequestIn, ctx: Manage) -> PrivacyRequestOut:
    return _request(ctx, requests.create_request(ctx, body))


@router.post("/requests/{request_id}/close")
def close_privacy_request(request_id: UUID, body: CloseRequestIn, ctx: Manage) -> PrivacyRequestOut:
    requests.close_request(ctx, request_id, body)
    return _request(ctx, request_id)


@router.post("/find")
def find_person(body: FindIn, ctx: Manage) -> list[Found]:
    return requests.find(ctx, body)


@router.post("/customers/{customer_id}/copy")
def copy_of_customer(customer_id: UUID, ctx: Manage) -> dict[str, Any]:
    """What is kept about a customer and the people there. Give it only to the person it is about."""
    return requests.copy_of_customer(ctx, customer_id)


@router.get("/notices")
def list_notices(
    ctx: Annotated[TenantContext, require("privacy:manage", "customer:create", "survey:create")],
) -> list[PrivacyNoticeOut]:
    """What people are told before their details are written down, in each language."""
    return requests.current_notices(ctx)


@router.post("/notices", status_code=201)
def publish_notice(body: NoticeIn, ctx: Manage) -> list[PrivacyNoticeOut]:
    return requests.publish_notice(ctx, body)


@router.get("/processing")
def list_processing(ctx: Manage) -> list[ActivityOut]:
    rows = ctx.db.execute(
        select(ProcessingActivity)
        .where(ProcessingActivity.tenant_id == ctx.tenant_id)
        .order_by(ProcessingActivity.is_active.desc(), ProcessingActivity.name)
    ).scalars()
    return [ActivityOut.model_validate(r) for r in rows]


@router.post("/processing", status_code=201)
def add_processing(body: ActivityIn, ctx: Manage) -> list[ActivityOut]:
    requests.save_activity(ctx, body)
    return list_processing(ctx)


@router.put("/processing/{activity_id}")
def change_processing(activity_id: UUID, body: ActivityPut, ctx: Manage) -> list[ActivityOut]:
    requests.save_activity(ctx, body, activity_id)
    return list_processing(ctx)
