from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import or_, select

from app.api.deps import (
    AuthDb,
    OptionalPrincipalDep,
    PrincipalDep,
    client_type,
    cookie_names,
    require_same_origin,
)
from app.core import redis
from app.core.config import get_settings
from app.core.context import client_ip
from app.core.db import set_context, uow
from app.core.errors import NotFound, PermissionDenied, Unauthenticated
from app.domains.access.models import MembershipRole, Role
from app.domains.identity import service
from app.domains.identity.models import User
from app.domains.identity.schemas import (
    ActiveTenant,
    AnnouncementOut,
    EmailIn,
    InvitationAcceptIn,
    InvitationInspectOut,
    InvitationTokenIn,
    LoginIn,
    LoginOut,
    MeOut,
    MfaConfirmIn,
    MfaConfirmOut,
    MfaEnrolOut,
    MfaVerifyIn,
    PasswordChangeIn,
    PasswordConfirmIn,
    PasswordResetIn,
    RefreshIn,
    RefreshOut,
    SessionOut,
    SwitchTenantIn,
    TokensOut,
    UserOut,
)
from app.domains.platform.models import Announcement
from app.security.authz import enforce_mfa, resolve
from app.security.sessions import ClientType, Principal

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_PATH = "/api/v1/auth"


def _deliver(response: Response, issued: service.Issued, client: ClientType) -> TokensOut | None:
    s = get_settings()
    if client == "native":
        return TokensOut(
            access_token=issued.access_token,
            refresh_token=issued.refresh_token,
            expires_in=s.access_token_ttl_seconds,
        )
    access, refresh = cookie_names()
    response.set_cookie(
        access,
        issued.access_token,
        max_age=s.access_token_ttl_seconds,
        path="/",
        httponly=True,
        secure=s.cookie_secure,
        samesite="strict",
    )
    response.set_cookie(
        refresh,
        issued.refresh_token,
        max_age=s.refresh_idle_ttl_seconds,
        path=REFRESH_PATH,
        httponly=True,
        secure=s.cookie_secure,
        samesite="strict",
    )
    return None


def _clear_cookies(response: Response) -> None:
    s = get_settings()
    access, refresh = cookie_names()
    response.delete_cookie(access, path="/", secure=s.cookie_secure, httponly=True, samesite="strict")
    response.delete_cookie(
        refresh, path=REFRESH_PATH, secure=s.cookie_secure, httponly=True, samesite="strict"
    )


def _web_origin(request: Request) -> ClientType:
    """Login and refresh have no CSRF token yet, so browsers are held to the origin allowlist."""
    client = client_type(request)
    if client == "web":
        require_same_origin(request)
    return client


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: AuthDb) -> LoginOut:
    client = _web_origin(request)
    if service.is_temporary_password(body.email, body.password):
        return LoginOut(status="join")
    user = service.check_password(db, body.email, body.password)
    if user.mfa_enabled:
        return LoginOut(status="mfa_required", mfa_token=service.start_mfa_challenge(user, client))
    issued = service.open_session(
        db, user, mfa=False, client_type=client, user_agent=request.headers.get("user-agent", "")
    )
    return LoginOut(status="authenticated", tokens=_deliver(response, issued, client))


@router.post("/mfa/verify")
def verify_mfa(body: MfaVerifyIn, request: Request, response: Response, db: AuthDb) -> LoginOut:
    client = _web_origin(request)
    user = service.finish_mfa_challenge(db, body.mfa_token, body.code, client)
    issued = service.open_session(
        db, user, mfa=True, client_type=client, user_agent=request.headers.get("user-agent", "")
    )
    return LoginOut(status="authenticated", tokens=_deliver(response, issued, client))


@router.post("/refresh")
def refresh(body: RefreshIn, request: Request, response: Response, db: AuthDb) -> RefreshOut:
    client = _web_origin(request)
    # The client type decides where the token may come from, so a browser token is never returned in a body.
    token = body.refresh_token if client == "native" else request.cookies.get(cookie_names()[1])
    if not token:
        raise Unauthenticated("Sign in again", code="session_ended")
    return RefreshOut(tokens=_deliver(response, service.refresh(db, token, client), client))


@router.post("/logout", status_code=204)
def logout(principal: PrincipalDep, response: Response, db: AuthDb) -> None:
    service.revoke_sessions(db, principal.user_id, only=principal.session_id, reason="logout")
    _clear_cookies(response)


@router.get("/me")
def me(principal: PrincipalDep) -> MeOut:
    with uow("auth", user_id=principal.user_id) as db:
        user = db.get_one(User, principal.user_id)
        user_out = UserOut(
            id=user.id, email=user.email, full_name=user.full_name, mfa_enabled=user.mfa_enabled
        )
        memberships = service.list_memberships(db, principal.user_id)
        is_admin = service.is_platform_admin(db, principal.user_id)
        support = service.support_tenants(db, principal.user_id) if is_admin else []
        now_ = datetime.now(UTC)
        news = db.execute(
            select(Announcement)
            .where(
                Announcement.starts_at <= now_,
                or_(Announcement.ends_at.is_(None), Announcement.ends_at > now_),
            )
            .order_by(Announcement.starts_at.desc())
            .limit(3)
        ).scalars()
        announcements = [AnnouncementOut.model_validate(a) for a in news]
    active, blocked = _active_tenant(principal)
    return MeOut(
        user=user_out,
        memberships=memberships,
        support_tenants=support,
        can_leave=bool(blocked in ("tenant_suspended", "tenant_closed") and _can_leave(principal)),
        announcements=announcements,
        active_tenant=active,
        tenant_blocked=blocked,
        is_platform_admin=is_admin,
        mfa_verified=principal.mfa,
        csrf_token=principal.csrf,
    )


def _can_leave(principal: Principal) -> bool:
    try:
        with uow("app", tenant_id=principal.tenant_id, user_id=principal.user_id) as db:
            ctx = resolve(db, principal, leaving=True)
            enforce_mfa(ctx)
            return ctx.grants.has("tenant:export")
    except PermissionDenied:
        return False


def _active_tenant(principal: Principal) -> tuple[ActiveTenant | None, str | None]:
    try:
        with uow("app", tenant_id=principal.tenant_id, user_id=principal.user_id) as db:
            ctx = resolve(db, principal)
            enforce_mfa(ctx)
            roles = db.execute(
                select(Role.name)
                .join(MembershipRole, MembershipRole.role_id == Role.id)
                .where(MembershipRole.membership_id == ctx.membership_id)
                .distinct()
                .order_by(Role.name)
            ).scalars()
            return (
                ActiveTenant(
                    id=ctx.tenant_id,
                    name=ctx.tenant.name,
                    base_currency=ctx.tenant.base_currency,
                    timezone=ctx.tenant.timezone,
                    roles=["Support, reading only"] if ctx.support else list(roles),
                    permissions=sorted(ctx.grants.tenant),
                    branch_permissions={b: sorted(p) for b, p in ctx.grants.branches.items()},
                    is_support=ctx.support,
                ),
                None,
            )
    except PermissionDenied as exc:
        return None, exc.code


@router.post("/switch-tenant")
def switch_tenant(
    body: SwitchTenantIn, principal: PrincipalDep, response: Response, db: AuthDb
) -> RefreshOut:
    set_context(db, user_id=principal.user_id)
    issued = service.switch_tenant(db, principal, body.tenant_id)
    return RefreshOut(tokens=_deliver(response, issued, principal.client_type))


@router.post("/password/forgot", status_code=202)
def forgot_password(body: EmailIn, db: AuthDb) -> None:
    service.request_password_reset(db, body.email)


@router.post("/password/reset", status_code=204)
def reset_password(body: PasswordResetIn, db: AuthDb) -> None:
    redis.enforce_limit(f"throttle:token-ip:{client_ip.get()}", limit=30, window=3600)
    service.reset_password(db, body.token, body.password)


@router.post("/password/change", status_code=204)
def change_password(body: PasswordChangeIn, principal: PrincipalDep, db: AuthDb) -> None:
    service.change_password(db, principal, body.current_password, body.new_password)


@router.post("/mfa/enrol")
def enrol_mfa(body: PasswordConfirmIn, principal: PrincipalDep, db: AuthDb) -> MfaEnrolOut:
    secret, uri = service.enrol_mfa(db, principal, body.password)
    return MfaEnrolOut(secret=secret, otpauth_uri=uri)


@router.post("/mfa/confirm")
def confirm_mfa(body: MfaConfirmIn, principal: PrincipalDep, response: Response, db: AuthDb) -> MfaConfirmOut:
    codes, issued = service.confirm_mfa(db, principal, body.code)
    return MfaConfirmOut(recovery_codes=codes, tokens=_deliver(response, issued, principal.client_type))


@router.post("/mfa/disable")
def disable_mfa(
    body: PasswordConfirmIn, principal: PrincipalDep, response: Response, db: AuthDb
) -> RefreshOut:
    issued = service.disable_mfa(db, principal, body.password)
    return RefreshOut(tokens=_deliver(response, issued, principal.client_type))


@router.get("/sessions")
def list_sessions(principal: PrincipalDep, db: AuthDb) -> list[SessionOut]:
    return [
        SessionOut(
            id=s.id,
            current=s.id == principal.session_id,
            client_type=s.client_type,
            user_agent=s.user_agent,
            ip_address=s.ip_address,
            created_at=s.created_at,
            last_seen_at=s.last_seen_at,
        )
        for s in service.list_sessions(db, principal.user_id)
    ]


@router.post("/sessions/revoke-others", status_code=204)
def revoke_other_sessions(principal: PrincipalDep, db: AuthDb) -> None:
    service.revoke_sessions(db, principal.user_id, keep=principal.session_id, reason="user_request")


@router.post("/sessions/{session_id}/revoke", status_code=204)
def revoke_session(session_id: UUID, principal: PrincipalDep, db: AuthDb) -> None:
    if not service.revoke_sessions(db, principal.user_id, only=session_id, reason="user_request"):
        raise NotFound("Session not found")


@router.post("/invitations/inspect")
def inspect_invitation(body: InvitationTokenIn) -> InvitationInspectOut:
    redis.enforce_limit(f"throttle:token-ip:{client_ip.get()}", limit=30, window=3600)
    with uow("auth", invitation_hash=service.invitation_hash(body.token)) as db:
        return service.inspect_invitation(db, body.token)


@router.post("/invitations/accept", status_code=204)
def accept_invitation(body: InvitationAcceptIn, principal: OptionalPrincipalDep) -> None:
    redis.enforce_limit(f"throttle:token-ip:{client_ip.get()}", limit=30, window=3600)
    with uow("auth", invitation_hash=service.invitation_hash(body.token)) as db:
        service.accept_invitation(db, body, principal)
