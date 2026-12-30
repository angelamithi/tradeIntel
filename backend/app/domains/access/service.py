"""Members, roles and invitations. Every change is bounded by what the actor holds."""

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select, union_all, update

from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, PermissionDenied, Unprocessable
from app.core.outbox import publish
from app.domains.access.models import (
    Invitation,
    InvitationRole,
    Membership,
    MembershipRole,
    Role,
    RolePermission,
    SystemRolePermission,
)
from app.domains.access.schemas import AssignmentOut, InvitationIn, RoleAssignment, RoleIn, RolePut
from app.domains.audit import service as audit
from app.domains.identity.models import User
from app.domains.tenancy import service as tenancy
from app.domains.tenancy.models import Branch
from app.security import crypto
from app.security.authz import TenantContext, compute_grants
from app.security.permissions import ALL_CODES, OWNER


def permissions_of(ctx: TenantContext, role_ids: Iterable[UUID]) -> dict[UUID, set[str]]:
    ids = list(role_ids)
    custom = select(RolePermission.role_id, RolePermission.permission_code).where(
        RolePermission.tenant_id == ctx.tenant_id, RolePermission.role_id.in_(ids)
    )
    system = (
        select(Role.id, SystemRolePermission.permission_code)
        .join(SystemRolePermission, SystemRolePermission.system_key == Role.system_key)
        .where(Role.tenant_id == ctx.tenant_id, Role.id.in_(ids))
    )
    result: dict[UUID, set[str]] = {i: set() for i in ids}
    for role_id, code in ctx.db.execute(union_all(custom, system)):
        result[role_id].add(code)
    return result


# --- Delegation rules -----------------------------------------------------------------------------------


def _ensure_within_own_rights(ctx: TenantContext, permissions: Iterable[str]) -> None:
    """Only tenant-wide rights count: someone limited to a branch cannot define or hand out roles."""
    # What the plan leaves out for everyone cannot be a step up for anybody.
    if set(permissions) - ctx.grants.tenant - ctx.grants.left_out:
        raise PermissionDenied(
            "You cannot grant permissions that you do not hold yourself",
            code="exceeds_own_permissions",
            permission=ctx.required,
        )


def _validate_assignments(ctx: TenantContext, assignments: Sequence[RoleAssignment]) -> None:
    if len({(a.role_id, a.branch_id) for a in assignments}) != len(assignments):
        raise Unprocessable("The same role was listed twice", code="duplicate_role")
    roles = {
        r.id: r
        for r in ctx.db.execute(
            select(Role).where(Role.tenant_id == ctx.tenant_id, Role.id.in_({a.role_id for a in assignments}))
        ).scalars()
    }
    branch_ids = {a.branch_id for a in assignments if a.branch_id}
    branches = set(
        ctx.db.execute(
            select(Branch.id).where(Branch.tenant_id == ctx.tenant_id, Branch.id.in_(branch_ids))
        ).scalars()
    )
    if any(a.role_id not in roles for a in assignments) or branch_ids - branches:
        raise Unprocessable("A role or branch was not found", code="unknown_role_or_branch")
    for a in assignments:
        if roles[a.role_id].system_key == OWNER:
            if a.scope_type != "tenant":
                raise Unprocessable("The owner role cannot be limited to a branch", code="invalid_scope")
            if not ctx.grants.is_owner:
                raise PermissionDenied(
                    "Only an owner can make someone an owner",
                    code="exceeds_own_permissions",
                    permission=ctx.required,
                )
    for permissions in permissions_of(ctx, roles).values():
        _ensure_within_own_rights(ctx, permissions)


def _get_member_to_change(ctx: TenantContext, membership_id: UUID) -> Membership:
    member = ctx.db.execute(
        select(Membership)
        .where(Membership.tenant_id == ctx.tenant_id, Membership.id == membership_id)
        .with_for_update()
    ).scalar_one_or_none()
    if member is None:
        raise NotFound("Member not found")
    if member.id == ctx.membership_id:
        raise PermissionDenied(
            "You cannot change your own access", code="self_change", permission=ctx.required
        )
    if not ctx.grants.covers(compute_grants(ctx.db, ctx.tenant_id, member.id)):
        raise PermissionDenied(
            "This member has more access than you", code="exceeds_own_permissions", permission=ctx.required
        )
    return member


def _ensure_owner_remains(ctx: TenantContext) -> None:
    ctx.db.flush()
    owners = ctx.db.execute(
        select(func.count())
        .select_from(Membership)
        .join(MembershipRole, MembershipRole.membership_id == Membership.id)
        .join(Role, Role.id == MembershipRole.role_id)
        .where(Membership.tenant_id == ctx.tenant_id, Membership.status == "active", Role.system_key == OWNER)
    ).scalar_one()
    if owners == 0:
        raise Conflict("The organisation must keep at least one active owner", code="last_owner")


def _describe(assignments: Iterable[RoleAssignment]) -> list[dict[str, str | None]]:
    return [
        {"role_id": str(a.role_id), "branch_id": str(a.branch_id) if a.branch_id else None}
        for a in assignments
    ]


def assignments_for(
    ctx: TenantContext, model: type[MembershipRole] | type[InvitationRole], owner_ids: Sequence[UUID]
) -> dict[UUID, list[AssignmentOut]]:
    owner = model.membership_id if model is MembershipRole else model.invitation_id  # type: ignore[union-attr]
    rows = ctx.db.execute(
        select(owner, Role.id, Role.name, model.scope_type, Branch.id, Branch.name)
        .join(Role, (Role.tenant_id == model.tenant_id) & (Role.id == model.role_id))
        .outerjoin(Branch, (Branch.tenant_id == model.tenant_id) & (Branch.id == model.branch_id))
        .where(model.tenant_id == ctx.tenant_id, owner.in_(owner_ids))
        .order_by(Role.name, Branch.name)
    )
    result: dict[UUID, list[AssignmentOut]] = {i: [] for i in owner_ids}
    for owner_id, role_id, role_name, scope, branch_id, branch_name in rows:
        result[owner_id].append(
            AssignmentOut(
                role_id=role_id,
                role_name=role_name,
                scope_type=scope,
                branch_id=branch_id,
                branch_name=branch_name,
            )
        )
    return result


# --- Members --------------------------------------------------------------------------------------------


def set_member_roles(ctx: TenantContext, membership_id: UUID, assignments: Sequence[RoleAssignment]) -> None:
    ctx.lock_access()
    member = _get_member_to_change(ctx, membership_id)
    if member.status == "removed":
        raise Conflict("This member was removed. Invite them again", code="member_removed")
    _validate_assignments(ctx, assignments)
    before = [
        RoleAssignment(
            role_id=r.role_id, scope_type="branch" if r.branch_id else "tenant", branch_id=r.branch_id
        )
        for r in ctx.db.execute(
            select(MembershipRole).where(
                MembershipRole.tenant_id == ctx.tenant_id, MembershipRole.membership_id == member.id
            )
        ).scalars()
    ]
    ctx.db.execute(
        delete(MembershipRole).where(
            MembershipRole.tenant_id == ctx.tenant_id, MembershipRole.membership_id == member.id
        )
    )
    ctx.db.add_all(
        MembershipRole(tenant_id=ctx.tenant_id, membership_id=member.id, **a.model_dump())
        for a in assignments
    )
    _ensure_owner_remains(ctx)
    audit.record(
        ctx.db,
        ctx.tenant_id,
        ctx.user_id,
        "membership.roles_changed",
        target=("membership", member.id),
        changes={"roles": [_describe(before), _describe(assignments)]},
    )


_TRANSITIONS = {
    "suspended": ({"active"}, "membership.suspended"),
    "active": ({"suspended"}, "membership.reactivated"),
    "removed": ({"active", "suspended"}, "membership.removed"),
}


def set_member_status(ctx: TenantContext, membership_id: UUID, status: str, reason: str) -> None:
    ctx.lock_access()
    member = _get_member_to_change(ctx, membership_id)
    allowed_from, action = _TRANSITIONS[status]
    if member.status not in allowed_from:
        raise Conflict(f"A member who is {member.status} cannot become {status}", code="invalid_transition")
    if status == "active":
        tenancy.ensure_seat(ctx.db, ctx.tenant_id, count_pending=False)
    before, member.status = member.status, status
    if status == "removed":
        ctx.db.execute(
            delete(MembershipRole).where(
                MembershipRole.tenant_id == ctx.tenant_id, MembershipRole.membership_id == member.id
            )
        )
    voided = 0
    if status != "active":
        # Somebody who loses access must not leave a way in for others.
        voided = len(
            ctx.db.execute(
                update(Invitation)
                .where(
                    Invitation.tenant_id == ctx.tenant_id,
                    Invitation.invited_by_user_id == member.user_id,
                    Invitation.status == "pending",
                )
                .values(status="revoked", token_hash=None)
                .returning(Invitation.id)
            ).all()
        )
    _ensure_owner_remains(ctx)
    tenancy.refresh_seat_usage(ctx.db, ctx.tenant_id)
    audit.record(
        ctx.db,
        ctx.tenant_id,
        ctx.user_id,
        action,
        target=("membership", member.id),
        changes={"status": [before, status]} | ({"invitations_revoked": voided} if voided else {}),
        reason=reason,
    )


# --- Roles ----------------------------------------------------------------------------------------------


def _check_role_body(ctx: TenantContext, body: RoleIn, *, existing: UUID | None = None) -> None:
    if unknown := body.permissions - ALL_CODES:
        raise Unprocessable(f"Unknown permissions: {', '.join(sorted(unknown))}", code="unknown_permission")
    _ensure_within_own_rights(ctx, body.permissions)
    clash = select(Role.id).where(Role.tenant_id == ctx.tenant_id, func.lower(Role.name) == body.name.lower())
    if existing:
        clash = clash.where(Role.id != existing)
    if ctx.db.execute(clash).first():
        raise Conflict("A role with this name already exists", code="duplicate_name")


def _custom_role(ctx: TenantContext, role_id: UUID) -> Role:
    role = ctx.db.execute(
        select(Role).where(Role.tenant_id == ctx.tenant_id, Role.id == role_id)
    ).scalar_one_or_none()
    if role is None:
        raise NotFound("Role not found")
    if role.system_key:
        raise Conflict("Default roles cannot be changed. Create a custom role instead", code="system_role")
    return role


def _write_permissions(ctx: TenantContext, role_id: UUID, permissions: set[str]) -> None:
    ctx.db.execute(
        delete(RolePermission).where(
            RolePermission.tenant_id == ctx.tenant_id, RolePermission.role_id == role_id
        )
    )
    ctx.db.add_all(
        RolePermission(tenant_id=ctx.tenant_id, role_id=role_id, permission_code=p) for p in permissions
    )


def create_role(ctx: TenantContext, body: RoleIn) -> UUID:
    ctx.lock_access()
    _check_role_body(ctx, body)
    role = Role(id=uuid4(), tenant_id=ctx.tenant_id, name=body.name, description=body.description)
    ctx.db.add(role)
    ctx.db.flush()
    _write_permissions(ctx, role.id, body.permissions)
    audit.record(
        ctx.db,
        ctx.tenant_id,
        ctx.user_id,
        "role.created",
        target=("role", role.id),
        changes={"name": body.name, "permissions": sorted(body.permissions)},
    )
    return role.id


def update_role(ctx: TenantContext, role_id: UUID, body: RolePut) -> None:
    ctx.lock_access()
    role = _custom_role(ctx, role_id)
    if role.version != body.version:
        raise Conflict("Someone else changed this. Reload and try again", code="stale_version")
    before = permissions_of(ctx, [role.id])[role.id]
    # Also checked against the old set: otherwise a role stronger than the actor could be stripped by them.
    _ensure_within_own_rights(ctx, before)
    _check_role_body(ctx, body, existing=role.id)
    changes = {
        "name": [role.name, body.name],
        "added": sorted(body.permissions - before),
        "removed": sorted(before - body.permissions),
    }
    role.name, role.description, role.version = body.name, body.description, role.version + 1
    _write_permissions(ctx, role.id, body.permissions)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "role.updated", target=("role", role.id), changes=changes
    )


def delete_role(ctx: TenantContext, role_id: UUID) -> None:
    ctx.lock_access()
    role = _custom_role(ctx, role_id)
    _ensure_within_own_rights(ctx, permissions_of(ctx, [role.id])[role.id])
    pending = (
        select(InvitationRole.id)
        .join(Invitation, Invitation.id == InvitationRole.invitation_id)
        .where(
            InvitationRole.tenant_id == ctx.tenant_id,
            InvitationRole.role_id == role.id,
            Invitation.status == "pending",
        )
    )
    assigned = select(MembershipRole.id).where(
        MembershipRole.tenant_id == ctx.tenant_id, MembershipRole.role_id == role.id
    )
    if ctx.db.execute(assigned.limit(1)).first() or ctx.db.execute(pending.limit(1)).first():
        raise Conflict("This role is still assigned or offered in an invitation", code="role_in_use")
    ctx.db.execute(delete(Role).where(Role.tenant_id == ctx.tenant_id, Role.id == role.id))
    audit.record(
        ctx.db,
        ctx.tenant_id,
        ctx.user_id,
        "role.deleted",
        target=("role", role_id),
        changes={"name": role.name},
    )


# --- Invitations ----------------------------------------------------------------------------------------


def _expiry() -> datetime:
    return datetime.now(UTC) + timedelta(hours=get_settings().invitation_ttl_hours)


def create_invitation(ctx: TenantContext, body: InvitationIn, *, by_hand: bool = False) -> Invitation:
    """`by_hand`: nothing is sent. The caller sets a temporary password in the same transaction."""
    ctx.lock_access()
    _validate_assignments(ctx, body.roles)
    member = (
        select(Membership.id)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.tenant_id == ctx.tenant_id, User.email == body.email, Membership.status != "removed"
        )
    )
    if ctx.db.execute(member).first():
        raise Conflict("This person is already a member", code="already_member")
    # An expired invitation no longer blocks a new one.
    ctx.db.execute(
        update(Invitation)
        .where(
            Invitation.tenant_id == ctx.tenant_id,
            Invitation.email == body.email,
            Invitation.status == "pending",
            Invitation.expires_at <= func.now(),
        )
        .values(status="revoked", token_hash=None)
    )
    pending = select(Invitation.id).where(
        Invitation.tenant_id == ctx.tenant_id, Invitation.email == body.email, Invitation.status == "pending"
    )
    if ctx.db.execute(pending).first():
        raise Conflict("An invitation is already pending for this address", code="already_invited")
    tenancy.ensure_seat(ctx.db, ctx.tenant_id, count_pending=True)
    invitation = Invitation(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        email=body.email,
        status="pending",
        expires_at=_expiry(),
        by_hand=by_hand,
        invited_by_user_id=ctx.user_id,
    )
    ctx.db.add(invitation)
    ctx.db.flush()
    ctx.db.add_all(
        InvitationRole(tenant_id=ctx.tenant_id, invitation_id=invitation.id, **a.model_dump())
        for a in body.roles
    )
    ctx.db.flush()
    ctx.db.refresh(invitation)
    if not by_hand:
        publish(ctx.db, "invitation.send", ctx.tenant_id, invitation_id=invitation.id)
    audit.record(
        ctx.db,
        ctx.tenant_id,
        ctx.user_id,
        "invitation.created",
        target=("invitation", invitation.id),
        changes={"roles": _describe(body.roles), "by_hand": by_hand},
    )
    return invitation


def _pending_invitation(ctx: TenantContext, invitation_id: UUID) -> Invitation:
    invitation = ctx.db.execute(
        select(Invitation)
        .where(Invitation.tenant_id == ctx.tenant_id, Invitation.id == invitation_id)
        .with_for_update()
    ).scalar_one_or_none()
    if invitation is None:
        raise NotFound("Invitation not found")
    if invitation.status != "pending":
        raise Conflict(f"This invitation is already {invitation.status}", code="invalid_transition")
    return invitation


def add_person(ctx: TenantContext, body: InvitationIn) -> tuple[Invitation, str]:
    """An account appears only when the person signs in and chooses a password, so nobody else ever knows it."""
    invitation = create_invitation(ctx, body, by_hand=True)
    return invitation, _temporary_password(ctx, invitation)


def _temporary_password(ctx: TenantContext, invitation: Invitation) -> str:
    password = crypto.new_temporary_password()
    invitation.token_hash, invitation.by_hand = crypto.sha256(password), True
    invitation.sent_at, invitation.expires_at = None, _expiry()
    audit.record(
        ctx.db,
        ctx.tenant_id,
        ctx.user_id,
        "invitation.temporary_password",
        target=("invitation", invitation.id),
    )
    ctx.db.flush()
    return password


def new_temporary_password(ctx: TenantContext, invitation_id: UUID) -> tuple[Invitation, str]:
    """Also for an invitation whose email did not arrive. What was sent before stops working."""
    ctx.lock_access()
    invitation = _offer_again(ctx, invitation_id)
    return invitation, _temporary_password(ctx, invitation)


def _offer_again(ctx: TenantContext, invitation_id: UUID) -> Invitation:
    """The pending invitation, if this person may still offer its roles."""
    invitation = _pending_invitation(ctx, invitation_id)
    offered = [
        RoleAssignment(
            role_id=r.role_id, scope_type="branch" if r.branch_id else "tenant", branch_id=r.branch_id
        )
        for r in ctx.db.execute(
            select(InvitationRole).where(
                InvitationRole.tenant_id == ctx.tenant_id, InvitationRole.invitation_id == invitation.id
            )
        ).scalars()
    ]
    _validate_assignments(ctx, offered)
    return invitation


def resend_invitation(ctx: TenantContext, invitation_id: UUID) -> Invitation:
    ctx.lock_access()
    invitation = _offer_again(ctx, invitation_id)
    invitation.token_hash, invitation.sent_at, invitation.expires_at = None, None, _expiry()
    invitation.by_hand = False
    publish(ctx.db, "invitation.send", ctx.tenant_id, invitation_id=invitation.id)
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "invitation.resent", target=("invitation", invitation.id)
    )
    return invitation


def revoke_invitation(ctx: TenantContext, invitation_id: UUID) -> None:
    invitation = _pending_invitation(ctx, invitation_id)
    invitation.status, invitation.token_hash = "revoked", None
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "invitation.revoked", target=("invitation", invitation.id)
    )
