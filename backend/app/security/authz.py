"""Tenant context and effective permissions. Deny by default."""

import json
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, union_all, update
from sqlalchemy.orm import Session

from app.core import redis
from app.core.errors import PermissionDenied
from app.domains.access.models import Membership, MembershipRole, Role, RolePermission, SystemRolePermission
from app.domains.identity.models import User
from app.domains.platform.models import SupportAccess
from app.domains.tenancy.models import USABLE_STATUSES, Subscription, Tenant
from app.security.permissions import (
    BRANCH_SCOPABLE,
    CATALOG_VERSION,
    OWNER,
    PRIVILEGED,
    SUPPORT_AREAS,
    codes_of,
)
from app.security.sessions import Principal

_CACHE_TTL = 300


@dataclass(frozen=True)
class Grants:
    tenant: frozenset[str] = frozenset()
    branches: dict[UUID, frozenset[str]] = field(default_factory=dict)
    is_owner: bool = False
    # Permissions that the plan leaves out. Nobody here holds them, whatever their role says.
    left_out: frozenset[str] = frozenset()

    def has(self, permission: str, branch_id: UUID | None = None) -> bool:
        return permission in self.tenant or (
            branch_id is not None and permission in self.branches.get(branch_id, frozenset())
        )

    def has_somewhere(self, permission: str) -> bool:
        return permission in self.tenant or any(permission in p for p in self.branches.values())

    def branch_filter(self, permission: str) -> list[UUID] | None:
        """Branches the permission covers, or None when it covers all of them."""
        if permission in self.tenant:
            return None
        return [b for b, perms in self.branches.items() if permission in perms]

    def covers(self, other: "Grants") -> bool:
        """True when `other` holds nothing beyond this set."""
        if other.is_owner and not self.is_owner:
            return False
        # What the plan leaves out for everyone cannot be a step up for anybody.
        mine = self.tenant | self.left_out
        return other.tenant <= mine and all(
            perms <= mine | self.branches.get(b, frozenset()) for b, perms in other.branches.items()
        )

    def without(self, codes: frozenset[str]) -> "Grants":
        branches = {b: p - codes for b, p in self.branches.items()}
        return Grants(self.tenant - codes, branches, self.is_owner, codes)

    @property
    def needs_mfa(self) -> bool:
        held = self.tenant.union(*self.branches.values())
        return bool(held & PRIVILEGED)

    def dump(self) -> str:
        return json.dumps(
            {
                "t": sorted(self.tenant),
                "b": {str(k): sorted(v) for k, v in self.branches.items()},
                "o": self.is_owner,
                "l": sorted(self.left_out),
            }
        )

    @staticmethod
    def load(raw: str) -> "Grants":
        d: dict[str, Any] = json.loads(raw)
        branches = {UUID(k): frozenset(v) for k, v in d["b"].items()}
        return Grants(frozenset(d["t"]), branches, d["o"], frozenset(d["l"]))


def compute_grants(db: Session, tenant_id: UUID, membership_id: UUID) -> Grants:
    base = (MembershipRole.branch_id, Role.system_key)
    joined = (
        select(*base, RolePermission.permission_code)
        .join(Role, (Role.tenant_id == MembershipRole.tenant_id) & (Role.id == MembershipRole.role_id))
        .join(
            RolePermission, (RolePermission.tenant_id == Role.tenant_id) & (RolePermission.role_id == Role.id)
        )
    )
    system = (
        select(*base, SystemRolePermission.permission_code)
        .join(Role, (Role.tenant_id == MembershipRole.tenant_id) & (Role.id == MembershipRole.role_id))
        .join(SystemRolePermission, SystemRolePermission.system_key == Role.system_key)
    )
    where = (MembershipRole.tenant_id == tenant_id, MembershipRole.membership_id == membership_id)
    tenant: set[str] = set()
    branches: dict[UUID, set[str]] = {}
    is_owner = False
    for branch_id, system_key, code in db.execute(union_all(joined.where(*where), system.where(*where))):
        if branch_id is None:
            tenant.add(code)
            is_owner = is_owner or system_key == OWNER
        elif code in BRANCH_SCOPABLE:
            # A permission that has no meaning for a single branch gives nothing when branch-scoped.
            branches.setdefault(branch_id, set()).add(code)
    return Grants(frozenset(tenant), {b: frozenset(p) for b, p in branches.items()}, is_owner)


@dataclass
class TenantContext:
    db: Session
    principal: Principal
    tenant: Tenant
    membership_id: UUID
    grants: Grants
    required: str | None = None
    support: bool = False  # A platform administrator with leave of the organisation. Reads only

    @property
    def tenant_id(self) -> UUID:
        return self.tenant.id

    @property
    def user_id(self) -> UUID:
        return self.principal.user_id

    def check(self, permission: str, branch_id: UUID | None = None) -> None:
        if not self.grants.has(permission, branch_id):
            raise PermissionDenied(permission=permission)

    def lock_access(self) -> None:
        """Serialise access changes in this tenant and invalidate cached permissions.

        Another change may have committed while we waited for the lock, so our own rights are read again.
        """
        version = bump_authz_version(self.db, self.tenant_id)
        if version != self.tenant.authz_version + 1:
            self.db.expire_all()
            fresh = resolve(self.db, self.principal)
            self.tenant, self.grants, self.membership_id = fresh.tenant, fresh.grants, fresh.membership_id
            if self.required and not self.grants.has_somewhere(self.required):
                raise PermissionDenied(permission=self.required)


def system_context(db: Session, tenant: Tenant) -> TenantContext:
    """For work of the software itself in one tenant. Holds no rights, and its user does not exist."""
    nobody = UUID(int=0)
    return TenantContext(db, Principal(nobody, nobody, tenant.id, False, "web", ""), tenant, nobody, Grants())


def bump_authz_version(db: Session, tenant_id: UUID) -> int:
    """Increment and return tenants.authz_version, taking the tenant row lock."""
    return db.execute(
        update(Tenant)
        .where(Tenant.id == tenant_id)
        .values(authz_version=Tenant.authz_version + 1)
        .returning(Tenant.authz_version)
        .execution_options(synchronize_session=False)
    ).scalar_one()


def _support(db: Session, principal: Principal) -> TenantContext | None:
    """The rights that an owner or administrator gave to one platform administrator for some hours."""
    row = db.execute(
        select(Tenant, SupportAccess.areas)
        .join(SupportAccess, SupportAccess.tenant_id == Tenant.id)
        .where(
            Tenant.id == principal.tenant_id,
            SupportAccess.user_id == principal.user_id,
            SupportAccess.status == "approved",
            SupportAccess.expires_at > func.now(),
        )
    ).one_or_none()
    if row is None:
        return None
    tenant, areas = row
    if not principal.mfa:
        raise PermissionDenied("Support access requires multi-factor authentication", code="mfa_required")
    codes = {"tenant:read_own", "branch:read_all"}.union(*(SUPPORT_AREAS.get(a, ()) for a in areas))
    grants = Grants(frozenset(codes)).without(_left_out(db, tenant.id))
    return TenantContext(db, principal, tenant, UUID(int=0), grants, support=True)


def _left_out(db: Session, tenant_id: UUID) -> frozenset[str]:
    off = db.execute(select(Subscription.modules_off).where(Subscription.tenant_id == tenant_id)).scalar_one()
    return codes_of(off)


def resolve(db: Session, principal: Principal, *, leaving: bool = False) -> TenantContext:
    """Build the context for the session's tenant. `db` must already carry that tenant and user.

    `leaving`: also while the organisation is suspended or closed, for the few pages that let it take its
    records away.
    """
    if principal.tenant_id is None:
        raise PermissionDenied("Choose an organisation first", code="no_active_tenant")
    row = db.execute(
        select(Tenant, Membership.id)
        .join(Membership, Membership.tenant_id == Tenant.id)
        .join(User, User.id == Membership.user_id)
        .where(
            Tenant.id == principal.tenant_id,
            User.is_active,
            Membership.user_id == principal.user_id,
            Membership.status == "active",
        )
    ).one_or_none()
    if row is None:
        support = None if leaving else _support(db, principal)
        if support is None:
            raise PermissionDenied("You are not an active member of this organisation", code="not_a_member")
        if support.tenant.status not in USABLE_STATUSES:
            raise PermissionDenied("This organisation is not active", code=f"tenant_{support.tenant.status}")
        return support
    tenant, membership_id = row
    if tenant.status not in USABLE_STATUSES and not leaving:
        raise PermissionDenied("This organisation is not active", code=f"tenant_{tenant.status}")
    key = f"tenant:{tenant.id}:user:{principal.user_id}:authz:{CATALOG_VERSION}:{tenant.authz_version}"
    if raw := redis.cache_get(key):
        grants = Grants.load(raw)
    else:
        grants = compute_grants(db, tenant.id, membership_id).without(_left_out(db, tenant.id))
        redis.cache_set(key, grants.dump(), _CACHE_TTL)
    return TenantContext(db, principal, tenant, membership_id, grants)


def enforce_mfa(ctx: TenantContext) -> None:
    if ctx.grants.needs_mfa and not ctx.principal.mfa:
        raise PermissionDenied("Your role requires multi-factor authentication", code="mfa_required")
