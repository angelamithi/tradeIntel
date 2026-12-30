"""Authentication, CSRF and permission dependencies.

Every route needs exactly one guard: `require(...)`, `PlatformDep`, `PrincipalDep` or an entry in the public
allowlist of tests/integration/test_route_guards.py, which fails for any route without one.
"""

from collections.abc import Callable, Iterator
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core import redis
from app.core.config import get_settings
from app.core.db import uow
from app.core.errors import Conflict, PermissionDenied, Unauthenticated
from app.domains.audit import service as audit
from app.domains.platform.models import PlatformAdmin
from app.security import crypto, sessions
from app.security.authz import TenantContext, enforce_mfa, resolve
from app.security.permissions import ALL_CODES
from app.security.sessions import ClientType, Principal

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def cookie_names() -> tuple[str, str]:
    """Access and refresh cookie names. The prefixes make browsers insist on Secure (and on Path=/)."""
    if get_settings().cookie_secure:
        return "__Host-ti_access", "__Secure-ti_refresh"
    return "ti_access", "ti_refresh"


def client_type(request: Request) -> ClientType:
    return "native" if request.headers.get("x-client-type") == "native" else "web"


def require_same_origin(request: Request) -> None:
    """For unsafe requests that rely on cookies. Browsers always send Origin on these."""
    if request.headers.get("origin") not in get_settings().allowed_origins:
        raise PermissionDenied("Cross-site request refused", code="origin_not_allowed")


def _authenticate(request: Request) -> Principal | None:
    header = request.headers.get("authorization", "")
    if header:
        scheme, _, token = header.partition(" ")
        principal = sessions.authenticate(token) if scheme.lower() == "bearer" else None
        transport: ClientType = "native"
    else:
        cookie = request.cookies.get(cookie_names()[0])
        principal = sessions.authenticate(cookie) if cookie else None
        transport = "web"
    # A token works only over the transport it was issued for, so the CSRF check cannot be skipped by
    # replaying a browser token as a bearer token.
    if principal is None or principal.client_type != transport:
        return None
    if transport == "web" and request.method not in SAFE_METHODS:
        require_same_origin(request)
        if not crypto.equal(request.headers.get("x-csrf-token", ""), principal.csrf):
            raise PermissionDenied("Reload the page and try again", code="csrf_failed")
    redis.enforce_limit(
        f"rate:user:{principal.user_id}", limit=get_settings().user_rate_limit_per_minute, window=60
    )
    request.state.principal = principal
    return principal


def get_principal(request: Request) -> Principal:
    principal = _authenticate(request)
    if principal is None:
        raise Unauthenticated()
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]
OptionalPrincipalDep = Annotated[Principal | None, Depends(_authenticate)]


def _auth_db() -> Iterator[Session]:
    with uow("auth") as db:
        yield db


# scope="function" ends the transaction before the response is sent. With the default scope, a client could be
# told "created" and the commit could still fail.
AuthDb = Annotated[Session, Depends(_auth_db, scope="function")]


def _same_tenant(request: Request, principal: Principal) -> None:
    """Not used to choose the tenant. It lets a browser tab that still shows tenant A find out that the
    session was switched to tenant B in another tab, instead of acting on B by mistake."""
    expected = request.headers.get("x-expected-tenant")
    if expected and expected != str(principal.tenant_id):
        raise Conflict("The organisation was changed in another tab. Reload the page", code="tenant_changed")


def require(*permissions: str) -> Any:
    """Tenant-plane guard: active tenant, active membership, MFA where needed, and any one of `permissions`.

    With several, the service must narrow what is returned, as for read_own and read_all.
    """
    if unknown := set(permissions) - ALL_CODES:
        raise ValueError(f"Unknown permissions {unknown}")

    def guard(request: Request, principal: PrincipalDep) -> Iterator[TenantContext]:
        _same_tenant(request, principal)
        with uow("app", tenant_id=principal.tenant_id, user_id=principal.user_id) as db:
            ctx = resolve(db, principal)
            enforce_mfa(ctx)
            if ctx.support:
                _support_request(request, ctx)
            held = [p for p in permissions if ctx.grants.has_somewhere(p)]
            if not held:
                raise PermissionDenied(permission=permissions[0])
            ctx.required = held[0]
            yield ctx

    _mark(guard, permissions)
    return Depends(guard, scope="function")


# Copies, files, pictures and the assistant are not for support, whatever part it may look at.
_NOT_FOR_SUPPORT = (
    "/documents",
    "/photos",
    "/export",
    "/pdf",
    "/pro-forma",
    "/ai/",
    "/field-data",
    "/audit-events",
)


def _support_request(request: Request, ctx: TenantContext) -> None:
    """Support looks and never touches. Each page it opens is in the trail of the organisation."""
    path = getattr(request.scope.get("route"), "path", "")
    if request.method not in SAFE_METHODS or any(p in path for p in _NOT_FOR_SUPPORT):
        raise PermissionDenied("Support access is for looking only", code="support_read_only")
    audit.record(
        ctx.db, ctx.tenant_id, ctx.user_id, "support.viewed", target=("page", path), actor_type="platform"
    )  # fmt: skip


def leaving(permission: str) -> Any:
    """As `require`, but also while the organisation is suspended or closed: it may take its records."""

    def guard(request: Request, principal: PrincipalDep) -> Iterator[TenantContext]:
        _same_tenant(request, principal)
        with uow("app", tenant_id=principal.tenant_id, user_id=principal.user_id) as db:
            ctx = resolve(db, principal, leaving=True)
            enforce_mfa(ctx)
            if not ctx.grants.has(permission):
                raise PermissionDenied(permission=permission)
            ctx.required = permission
            yield ctx

    _mark(guard, (permission,))
    return Depends(guard, scope="function")


def _mark(guard: Callable[..., Any], permissions: tuple[str, ...]) -> None:
    guard.permissions = permissions  # type: ignore[attr-defined]


class PlatformContext:
    def __init__(self, db: Session, principal: Principal) -> None:
        self.db = db
        self.user_id = principal.user_id


def _platform(principal: PrincipalDep) -> Iterator[PlatformContext]:
    with uow("platform", user_id=principal.user_id) as db:
        if db.get(PlatformAdmin, principal.user_id) is None:
            raise PermissionDenied(code="not_platform_admin")
        if not principal.mfa:
            raise PermissionDenied(
                "Platform access requires multi-factor authentication", code="mfa_required"
            )
        yield PlatformContext(db, principal)


PlatformDep = Annotated[PlatformContext, Depends(_platform, scope="function")]
