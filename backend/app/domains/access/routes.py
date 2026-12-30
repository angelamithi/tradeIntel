from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select

from app.api.deps import require
from app.core import idempotency
from app.core.errors import NotFound
from app.core.idempotency import IdempotencyKey
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.access import service
from app.domains.access.models import (
    Invitation,
    InvitationRole,
    Membership,
    MembershipRole,
    Permission,
    Role,
)
from app.domains.access.schemas import (
    AssignmentOut,
    InvitationIn,
    InvitationOut,
    MemberOut,
    MemberRolesIn,
    PermissionOut,
    ReasonIn,
    RoleIn,
    RoleOut,
    RolePut,
    TemporaryPasswordOut,
)
from app.domains.identity.models import User
from app.security.authz import TenantContext

router = APIRouter()
Paging = Annotated[PageParams, Depends(page_params)]

# --- Members ---

# Only the columns ti_app may read. Selecting the User entity would ask for the password hash and fail.
_MEMBER = (User.email, User.full_name, User.mfa_enabled)


def _member(row: Any, roles: dict[UUID, list[AssignmentOut]]) -> MemberOut:
    membership, email, full_name, mfa_enabled = row
    return MemberOut(
        id=membership.id,
        user_id=membership.user_id,
        email=email,
        full_name=full_name,
        mfa_enabled=mfa_enabled,
        status=membership.status,
        roles=roles.get(membership.id, []),
        created_at=membership.created_at,
    )


def _get_member(ctx: TenantContext, membership_id: UUID) -> MemberOut:
    row = ctx.db.execute(
        select(Membership, *_MEMBER)
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == ctx.tenant_id, Membership.id == membership_id)
    ).one_or_none()
    if row is None:
        raise NotFound("Member not found")
    return _member(row, service.assignments_for(ctx, MembershipRole, [membership_id]))


@router.get("/memberships", tags=["memberships"])
def list_members(
    ctx: Annotated[TenantContext, require("membership:read_all")],
    page: Paging,
    q: Annotated[str | None, Query(max_length=100)] = None,
    include_removed: bool = False,
) -> Page[MemberOut]:
    stmt = (
        select(Membership, *_MEMBER)
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == ctx.tenant_id)
    )
    if not include_removed:
        stmt = stmt.where(Membership.status != "removed")
    if q:
        stmt = stmt.where(
            User.email.icontains(q, autoescape=True) | User.full_name.icontains(q, autoescape=True)
        )
    result = paginate(ctx.db, stmt, Membership, page, lambda r: _member(r, {}))
    roles = service.assignments_for(ctx, MembershipRole, [m.id for m in result.items])
    for member in result.items:
        member.roles = roles[member.id]
    return result


@router.get("/memberships/{membership_id}", tags=["memberships"])
def get_member(
    membership_id: UUID, ctx: Annotated[TenantContext, require("membership:read_all")]
) -> MemberOut:
    return _get_member(ctx, membership_id)


@router.put("/memberships/{membership_id}/roles", tags=["memberships"])
def set_member_roles(
    membership_id: UUID, body: MemberRolesIn, ctx: Annotated[TenantContext, require("role:assign")]
) -> MemberOut:
    service.set_member_roles(ctx, membership_id, body.roles)
    return _get_member(ctx, membership_id)


def _status(ctx: TenantContext, membership_id: UUID, status: str, reason: str) -> MemberOut:
    service.set_member_status(ctx, membership_id, status, reason)
    return _get_member(ctx, membership_id)


ManageMembers = Annotated[TenantContext, require("membership:manage")]


@router.post("/memberships/{membership_id}/suspend", tags=["memberships"])
def suspend_member(membership_id: UUID, body: ReasonIn, ctx: ManageMembers) -> MemberOut:
    return _status(ctx, membership_id, "suspended", body.reason)


@router.post("/memberships/{membership_id}/reactivate", tags=["memberships"])
def reactivate_member(membership_id: UUID, body: ReasonIn, ctx: ManageMembers) -> MemberOut:
    return _status(ctx, membership_id, "active", body.reason)


@router.post("/memberships/{membership_id}/remove", tags=["memberships"])
def remove_member(membership_id: UUID, body: ReasonIn, ctx: ManageMembers) -> MemberOut:
    return _status(ctx, membership_id, "removed", body.reason)


# --- Roles ---


def _roles(ctx: TenantContext, role_id: UUID | None = None) -> list[RoleOut]:
    counts = (
        select(MembershipRole.role_id, func.count(MembershipRole.membership_id.distinct()).label("n"))
        .where(MembershipRole.tenant_id == ctx.tenant_id)
        .group_by(MembershipRole.role_id)
        .subquery()
    )
    stmt = (
        select(Role, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.role_id == Role.id)
        .where(Role.tenant_id == ctx.tenant_id)
        .order_by(Role.system_key.is_(None), Role.name)
    )
    if role_id:
        stmt = stmt.where(Role.id == role_id)
    rows = ctx.db.execute(stmt).all()
    permissions = service.permissions_of(ctx, [r.id for r, _ in rows])
    return [
        RoleOut(
            id=r.id,
            name=r.name,
            description=r.description,
            is_system=r.system_key is not None,
            permissions=sorted(permissions[r.id]),
            member_count=n,
            version=r.version,
        )
        for r, n in rows
    ]


@router.get("/permissions", tags=["roles"])
def list_permissions(ctx: Annotated[TenantContext, require("role:read_all")]) -> list[PermissionOut]:
    return [
        PermissionOut(
            code=p.code,
            description=p.description,
            privileged=p.privileged,
            branch_scopable=p.branch_scopable,
        )
        for p in ctx.db.execute(select(Permission).order_by(Permission.code)).scalars()
    ]


@router.get("/roles", tags=["roles"])
def list_roles(ctx: Annotated[TenantContext, require("role:read_all")]) -> list[RoleOut]:
    return _roles(ctx)


ManageRoles = Annotated[TenantContext, require("role:manage")]


@router.post("/roles", status_code=201, tags=["roles"])
def create_role(body: RoleIn, response: Response, ctx: ManageRoles, key: IdempotencyKey = None) -> RoleOut:
    return idempotency.run(
        ctx.db,
        response,
        key=key,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        operation="POST /roles",
        body=body,
        model=RoleOut,
        action=lambda: _roles(ctx, service.create_role(ctx, body))[0],
    )


@router.put("/roles/{role_id}", tags=["roles"])
def update_role(role_id: UUID, body: RolePut, ctx: ManageRoles) -> RoleOut:
    service.update_role(ctx, role_id, body)
    return _roles(ctx, role_id)[0]


@router.delete("/roles/{role_id}", status_code=204, tags=["roles"])
def delete_role(role_id: UUID, ctx: ManageRoles) -> None:
    service.delete_role(ctx, role_id)


# --- Invitations ---


def _invitation(inv: Invitation, roles: dict[UUID, list[AssignmentOut]]) -> InvitationOut:
    expired = inv.status == "pending" and inv.expires_at <= datetime.now(UTC)
    return InvitationOut.model_validate(
        {
            "id": inv.id,
            "by_hand": inv.by_hand,
            "email": inv.email,
            "status": "expired" if expired else inv.status,
            "roles": roles.get(inv.id, []),
            "sent_at": inv.sent_at,
            "expires_at": inv.expires_at,
            "created_at": inv.created_at,
        }
    )


@router.get("/invitations", tags=["invitations"])
def list_invitations(
    ctx: Annotated[TenantContext, require("invitation:read_all")], page: Paging, pending_only: bool = False
) -> Page[InvitationOut]:
    stmt = select(Invitation).where(Invitation.tenant_id == ctx.tenant_id)
    if pending_only:
        stmt = stmt.where(Invitation.status == "pending", Invitation.expires_at > func.now())
    result = paginate(ctx.db, stmt, Invitation, page, lambda r: _invitation(r[0], {}))
    roles = service.assignments_for(ctx, InvitationRole, [i.id for i in result.items])
    for item in result.items:
        item.roles = roles[item.id]
    return result


@router.post("/invitations", status_code=201, tags=["invitations"])
def create_invitation(
    body: InvitationIn,
    response: Response,
    ctx: Annotated[TenantContext, require("invitation:create")],
    key: IdempotencyKey = None,
) -> InvitationOut:
    def action() -> InvitationOut:
        inv = service.create_invitation(ctx, body)
        return _invitation(inv, service.assignments_for(ctx, InvitationRole, [inv.id]))

    return idempotency.run(
        ctx.db,
        response,
        key=key,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        operation="POST /invitations",
        body=body,
        model=InvitationOut,
        action=action,
    )


def _temporary(ctx: TenantContext, made: tuple[Invitation, str]) -> TemporaryPasswordOut:
    inv, password = made
    roles = service.assignments_for(ctx, InvitationRole, [inv.id])
    return TemporaryPasswordOut(invitation=_invitation(inv, roles), temporary_password=password)


# Without an Idempotency-Key: the answer would have to be stored, and with it the password. A second try is
# refused because the first one exists, and then a new password can be made.
@router.post("/invitations/by-hand", status_code=201, tags=["invitations"])
def add_person(
    body: InvitationIn, ctx: Annotated[TenantContext, require("invitation:create")]
) -> TemporaryPasswordOut:
    """Add a person without an email. They sign in with the temporary password and choose their own."""
    return _temporary(ctx, service.add_person(ctx, body))


@router.post("/invitations/{invitation_id}/temporary-password", tags=["invitations"])
def new_temporary_password(
    invitation_id: UUID, ctx: Annotated[TenantContext, require("invitation:create")]
) -> TemporaryPasswordOut:
    return _temporary(ctx, service.new_temporary_password(ctx, invitation_id))


@router.post("/invitations/{invitation_id}/resend", tags=["invitations"])
def resend_invitation(
    invitation_id: UUID, ctx: Annotated[TenantContext, require("invitation:create")]
) -> InvitationOut:
    inv = service.resend_invitation(ctx, invitation_id)
    return _invitation(inv, service.assignments_for(ctx, InvitationRole, [inv.id]))


@router.post("/invitations/{invitation_id}/revoke", status_code=204, tags=["invitations"])
def revoke_invitation(invitation_id: UUID, ctx: Annotated[TenantContext, require("invitation:void")]) -> None:
    service.revoke_invitation(ctx, invitation_id)
