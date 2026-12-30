"""Sign-in, sessions, MFA, password reset and invitation acceptance. Runs in the identity plane (ti_auth)."""

import json
import re
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pyotp
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core import redis
from app.core.config import get_settings
from app.core.context import client_ip
from app.core.db import set_context, uow
from app.core.errors import (
    Conflict,
    NotFound,
    PermissionDenied,
    TooManyRequests,
    Unauthenticated,
    Unprocessable,
)
from app.core.outbox import publish
from app.domains.access.models import (
    Invitation,
    InvitationRole,
    Membership,
    MembershipRole,
    Role,
)
from app.domains.audit import service as audit
from app.domains.identity.models import (
    MfaRecoveryCode,
    PasswordResetToken,
    RefreshToken,
    User,
    UserMfa,
    UserSession,
)
from app.domains.identity.schemas import InvitationAcceptIn, InvitationInspectOut, MembershipSummary
from app.domains.platform.models import PlatformAdmin, SupportAccess
from app.domains.tenancy import service as tenancy
from app.domains.tenancy.models import USABLE_STATUSES, Tenant
from app.security import crypto, sessions
from app.security.authz import bump_authz_version
from app.security.sessions import ClientType, Principal

THROTTLE_WINDOW = 900
ACCOUNT_IP_LIMIT = 5
ACCOUNT_LIMIT = 50
IP_LIMIT = 100
MFA_CHALLENGE_TTL = 300
MFA_ATTEMPTS = 5


@dataclass(frozen=True)
class Issued:
    access_token: str
    refresh_token: str
    session_id: UUID


def _now() -> datetime:
    return datetime.now(UTC)


# --- Sign-in -----------------------------------------------------------------------------------------------


def _login_keys(email: str) -> tuple[tuple[str, int], ...]:
    account, ip = crypto.sha256(email), client_ip.get()
    # Narrowest first. An attempt stopped by one limit does not count against the wider ones, so somebody
    # hammering from one address cannot lock the owner out everywhere.
    return (
        (f"throttle:login:{account}:{ip}", ACCOUNT_IP_LIMIT),
        (f"throttle:login:{account}", ACCOUNT_LIMIT),
        (f"throttle:login-ip:{ip}", IP_LIMIT),
    )


def _reserve_attempt(*keys: tuple[str, int]) -> None:
    """Count the attempt before checking it. Counting afterwards lets parallel guesses all pass."""
    for key, limit in keys:
        if redis.hit(key, window=THROTTLE_WINDOW) > limit:
            raise TooManyRequests(
                "Too many attempts. Try again later", headers={"Retry-After": str(THROTTLE_WINDOW)}
            )


_TEMPORARY = re.compile(r"[a-z0-9]{4}(-[a-z0-9]{4}){4}")


def is_temporary_password(email: str, password: str) -> bool:
    """Whether somebody was added by hand with this address and temporary password, and has not joined yet."""
    if not _TEMPORARY.fullmatch(password):
        return False
    _reserve_attempt(*_login_keys(email))
    with uow("auth", invitation_hash=invitation_hash(password)) as db:
        try:
            invitation, _ = _find_invitation(db, password)
        except NotFound:
            return False
        return invitation.by_hand and invitation.email == email


def check_password(db: Session, email: str, password: str) -> User:
    _reserve_attempt(*_login_keys(email))
    # The lock lasts until the session row is committed. A password reset waits for it and then revokes that
    # session too; without it, a login that had already checked the old password would survive the reset.
    user = db.execute(
        select(User).where(User.email == email).with_for_update(key_share=True)
    ).scalar_one_or_none()
    if not crypto.verify_password(user.password_hash if user else None, password) or not (
        user and user.is_active
    ):
        audit.record_identity(db, user.id if user else None, "login.password", outcome="failure")
        # Same answer for an unknown address, a wrong password and a disabled account.
        raise Unauthenticated("Email or password is incorrect", code="invalid_credentials", commit=True)
    if crypto.needs_rehash(user.password_hash):
        user.password_hash = crypto.hash_password(password)
    return user


def start_mfa_challenge(user: User, client_type: ClientType) -> str:
    token = crypto.new_token()
    value = json.dumps({"u": str(user.id), "c": client_type, "p": crypto.sha256(user.password_hash)})
    with redis.fail_closed():
        redis.state().set(f"mfa-challenge:{crypto.sha256(token)}", value, ex=MFA_CHALLENGE_TTL)
    return token


def finish_mfa_challenge(db: Session, token: str, code: str, client_type: ClientType) -> User:
    key = f"mfa-challenge:{crypto.sha256(token)}"
    with redis.fail_closed():
        raw = redis.state().get(key)
    expired = Unauthenticated("Sign in again", code="mfa_challenge_expired")
    if not isinstance(raw, str):
        raise expired
    data = json.loads(raw)
    if data["c"] != client_type:
        raise expired
    user_id = UUID(data["u"])
    # Counted per user as well, so that starting new challenges does not give more guesses.
    attempts = redis.hit(f"{key}:attempts", window=MFA_CHALLENGE_TTL)
    user_attempts = redis.hit(f"throttle:mfa:{user_id}", window=THROTTLE_WINDOW)
    if attempts > MFA_ATTEMPTS or user_attempts > MFA_ATTEMPTS * 3:
        with redis.fail_closed():
            redis.state().delete(key)
        raise TooManyRequests("Too many incorrect codes. Sign in again later")
    user = db.execute(select(User).where(User.id == user_id).with_for_update(key_share=True)).scalar_one()
    if not crypto.equal(data["p"], crypto.sha256(user.password_hash)):
        raise expired  # The password was changed after the first step.
    if not user.is_active or not verify_mfa_code(db, user_id, code):
        audit.record_identity(db, user_id, "login.mfa", outcome="failure")
        raise Unauthenticated("The code is incorrect", code="invalid_mfa_code", commit=True)
    with redis.fail_closed():
        redis.state().delete(key, f"{key}:attempts", f"throttle:mfa:{user_id}")
    return user


def open_session(db: Session, user: User, *, mfa: bool, client_type: ClientType, user_agent: str) -> Issued:
    set_context(db, user_id=user.id)
    usable = [m.tenant_id for m in list_memberships(db, user.id) if m.tenant_status in USABLE_STATUSES]
    session = UserSession(
        id=uuid4(),
        user_id=user.id,
        active_tenant_id=usable[0] if len(usable) == 1 else None,
        client_type=client_type,
        mfa_verified=mfa,
        user_agent=user_agent[:300],
        ip_address=client_ip.get(),
        expires_at=_now() + timedelta(seconds=get_settings().session_absolute_ttl_seconds),
    )
    db.add(session)
    db.flush()
    audit.record_identity(db, user.id, "login", changes={"mfa": mfa, "client": client_type})
    with redis.fail_closed():
        account_ip, account, ip = (key for key, _ in _login_keys(user.email))
        redis.state().delete(account_ip, account)
        if not mfa:
            redis.state().decr(ip)  # A successful sign-in does not count against a shared address.
    return _issue(db, session)


def _issue(db: Session, session: UserSession) -> Issued:
    """Issue an access and refresh pair for a session whose row the caller has inserted or locked."""
    refresh = crypto.new_token()
    idle = _now() + timedelta(seconds=get_settings().refresh_idle_ttl_seconds)
    db.add(
        RefreshToken(
            session_id=session.id,
            token_hash=crypto.sha256(refresh),
            expires_at=min(idle, session.expires_at),
        )
    )
    db.flush()
    access = sessions.issue(
        session.id,
        session.user_id,
        session.active_tenant_id,
        session.mfa_verified,
        "native" if session.client_type == "native" else "web",
    )
    return Issued(access, refresh, session.id)


def _lock_session(db: Session, session_id: UUID) -> UserSession:
    session = db.execute(
        select(UserSession).where(UserSession.id == session_id).with_for_update()
    ).scalar_one_or_none()
    if session is None or session.revoked_at or session.expires_at <= _now():
        raise Unauthenticated("Sign in again", code="session_ended")
    return session


def rotate(db: Session, principal: Principal, *, mfa: bool | None = None) -> Issued:
    """Replace every token of the current session, for example after its rights changed."""
    session = _lock_session(db, principal.session_id)
    if mfa is not None:
        session.mfa_verified = mfa
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.session_id == session.id, RefreshToken.used_at.is_(None))
        .values(used_at=func.now())
    )
    return _issue(db, session)


def refresh(db: Session, token: str, client_type: ClientType) -> Issued:
    where = RefreshToken.token_hash == crypto.sha256(token)
    session_id = db.execute(select(RefreshToken.session_id).where(where)).scalar_one_or_none()
    if session_id is None:
        raise Unauthenticated("Sign in again", code="session_ended")
    # Lock the session before the token, in the same order as `rotate`, so that the two cannot deadlock.
    session = _lock_session(db, session_id)
    row = db.execute(select(RefreshToken).where(where).with_for_update()).scalar_one()
    if row.expires_at <= _now():
        raise Unauthenticated("Sign in again", code="session_ended")
    if session.client_type != client_type:
        raise Unauthenticated("Sign in again", code="session_ended")
    if row.used_at is not None:
        # The token was stolen, or a client sent it twice. Either way the session cannot be trusted.
        revoke_sessions(db, session.user_id, only=session.id, reason="refresh_token_reuse")
        audit.record_identity(db, session.user_id, "session.refresh_reuse", outcome="denied")
        raise Unauthenticated("Sign in again", code="session_ended", commit=True)
    if not db.get_one(User, session.user_id).is_active:
        raise Unauthenticated("Sign in again", code="session_ended")
    row.used_at = _now()
    session.last_seen_at = _now()
    return _issue(db, session)


def revoke_sessions(
    db: Session, user_id: UUID, *, reason: str, only: UUID | None = None, keep: UUID | None = None
) -> int:
    """Revoke sessions of one user. The row lock is held while Redis is cleared, so a refresh cannot race."""
    stmt = (
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=func.now(), revoked_reason=reason)
        .returning(UserSession.id)
        .execution_options(synchronize_session=False)
    )
    if only:
        stmt = stmt.where(UserSession.id == only)
    if keep:
        stmt = stmt.where(UserSession.id != keep)
    ids = list(db.execute(stmt).scalars())
    sessions.drop(ids)
    return len(ids)


def list_sessions(db: Session, user_id: UUID) -> list[UserSession]:
    return list(
        db.execute(
            select(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > func.now(),
            )
            .order_by(UserSession.last_seen_at.desc())
            .limit(50)
        ).scalars()
    )


# --- Tenants of a user ----------------------------------------------------------------------------------


def list_memberships(db: Session, user_id: UUID) -> list[MembershipSummary]:
    """Needs user context without tenant context."""
    rows = db.execute(
        select(Tenant.id, Tenant.name, Tenant.status)
        .join(Membership, Membership.tenant_id == Tenant.id)
        .where(Membership.user_id == user_id, Membership.status == "active")
        .order_by(Tenant.name)
    )
    return [MembershipSummary(tenant_id=i, tenant_name=n, tenant_status=s) for i, n, s in rows]


def support_tenants(db: Session, user_id: UUID) -> list[MembershipSummary]:
    """Organisations that let this platform administrator look right now. Needs user context only."""
    rows = db.execute(
        select(SupportAccess.tenant_id, Tenant.name, Tenant.status)
        .join(Tenant, Tenant.id == SupportAccess.tenant_id)
        .where(
            SupportAccess.user_id == user_id,
            SupportAccess.status == "approved",
            SupportAccess.expires_at > func.now(),
        )
        .order_by(Tenant.name)
    )
    return [MembershipSummary(tenant_id=i, tenant_name=n, tenant_status=s) for i, n, s in rows]


def switch_tenant(db: Session, principal: Principal, tenant_id: UUID) -> Issued:
    match = [m for m in list_memberships(db, principal.user_id) if m.tenant_id == tenant_id]
    if not match and any(t.tenant_id == tenant_id for t in support_tenants(db, principal.user_id)):
        # The organisation let this platform administrator look. `authz.resolve` checks it again each time.
        _lock_session(db, principal.session_id).active_tenant_id = tenant_id
        db.flush()
        audit.record_identity(db, principal.user_id, "support.entered", changes={"tenant_id": str(tenant_id)})
        return rotate(db, principal)
    if not match:
        audit.record_identity(
            db,
            principal.user_id,
            "tenant.switch",
            outcome="denied",
            changes={"requested_tenant_id": str(tenant_id)},
        )
        raise NotFound("Organisation not found", commit=True)
    # Also when it is suspended or closed: every page refuses, except those for taking the records away.
    _lock_session(db, principal.session_id).active_tenant_id = tenant_id
    db.flush()
    audit.record_identity(db, principal.user_id, "tenant.switch", changes={"tenant_id": str(tenant_id)})
    return rotate(db, principal)


def is_platform_admin(db: Session, user_id: UUID) -> bool:
    return db.get(PlatformAdmin, user_id) is not None


# --- Passwords ------------------------------------------------------------------------------------------


def confirm_password(db: Session, user_id: UUID, password: str) -> User:
    """Step-up check inside a session. Throttled, because a stolen session could be used to guess."""
    key = f"throttle:confirm:{user_id}"
    _reserve_attempt((key, ACCOUNT_IP_LIMIT))
    user = db.get_one(User, user_id)
    if not crypto.verify_password(user.password_hash, password):
        audit.record_identity(db, user_id, "password.confirm", outcome="failure")
        raise Unprocessable("The password is incorrect", code="invalid_password", commit=True)
    with redis.fail_closed():
        redis.state().delete(key)
    return user


def change_password(db: Session, principal: Principal, current: str, new: str) -> None:
    user = confirm_password(db, principal.user_id, current)
    user.password_hash = crypto.hash_password(new)
    revoke_sessions(db, user.id, reason="password_changed", keep=principal.session_id)
    audit.record_identity(db, user.id, "password.changed")


def request_password_reset(db: Session, email: str) -> None:
    """Always succeeds, so the response does not reveal whether the address has an account."""
    redis.enforce_limit(f"throttle:reset-ip:{client_ip.get()}", limit=20, window=3600)
    if redis.hit(f"throttle:reset:{crypto.sha256(email)}", window=3600) > 3:
        return
    user_id = db.execute(select(User.id).where(User.email == email, User.is_active)).scalar_one_or_none()
    if user_id:
        publish(db, "password_reset.requested", None, user_id=user_id)
        audit.record_identity(db, user_id, "password.reset_requested")


def create_reset_token(db: Session, user_id: UUID) -> tuple[str, str]:
    """Called by the worker. Returns (email, raw token) and replaces any earlier link."""
    token = crypto.new_token()
    db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user_id, PasswordResetToken.used_at.is_(None))
        .values(used_at=func.now())
    )
    db.add(
        PasswordResetToken(
            user_id=user_id,
            token_hash=crypto.sha256(token),
            expires_at=_now() + timedelta(minutes=get_settings().password_reset_ttl_minutes),
        )
    )
    return db.get_one(User, user_id).email, token


def reset_password(db: Session, token: str, new_password: str) -> None:
    row = db.execute(
        select(PasswordResetToken)
        .where(PasswordResetToken.token_hash == crypto.sha256(token))
        .with_for_update()
    ).scalar_one_or_none()
    if row is None or row.used_at or row.expires_at <= _now():
        raise Unprocessable("This link has expired or was already used", code="invalid_token")
    row.used_at = _now()
    user = db.get_one(User, row.user_id)
    user.password_hash = crypto.hash_password(new_password)
    if user.email_verified_at is None:
        # The account was made without proof that the address is theirs. This link is the proof, so whoever set up
        # the second factor before may have been somebody else.
        user.email_verified_at, user.mfa_enabled = _now(), False
        db.execute(delete(UserMfa).where(UserMfa.user_id == user.id))
        db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
    revoke_sessions(db, user.id, reason="password_reset")
    audit.record_identity(db, user.id, "password.reset")


# --- MFA ------------------------------------------------------------------------------------------------


def enrol_mfa(db: Session, principal: Principal, password: str) -> tuple[str, str]:
    user = confirm_password(db, principal.user_id, password)
    if user.mfa_enabled:
        raise Conflict("Multi-factor authentication is already on", code="mfa_already_enabled")
    secret = pyotp.random_base32()
    db.execute(delete(UserMfa).where(UserMfa.user_id == user.id))
    db.add(UserMfa(user_id=user.id, secret_encrypted=crypto.encrypt(secret)))
    return secret, pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="TradeIntel")


def confirm_mfa(db: Session, principal: Principal, code: str) -> tuple[list[str], Issued]:
    if redis.hit(f"throttle:mfa-confirm:{principal.user_id}", window=THROTTLE_WINDOW) > MFA_ATTEMPTS * 2:
        raise TooManyRequests()
    user = db.get_one(User, principal.user_id)
    if user.mfa_enabled:
        raise Conflict("Multi-factor authentication is already on", code="mfa_already_enabled")
    if not _verify_totp(db, user.id, code, confirmed=False):
        raise Unprocessable("The code is incorrect", code="invalid_mfa_code")
    db.execute(update(UserMfa).where(UserMfa.user_id == user.id).values(confirmed_at=func.now()))
    user.mfa_enabled = True
    codes = [f"{secrets.token_hex(4)}-{secrets.token_hex(4)}" for _ in range(10)]
    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
    db.add_all(MfaRecoveryCode(user_id=user.id, code_hash=crypto.sha256(c)) for c in codes)
    # Other sessions were opened without a second factor.
    revoke_sessions(db, user.id, reason="mfa_enabled", keep=principal.session_id)
    audit.record_identity(db, user.id, "mfa.enabled")
    return codes, rotate(db, principal, mfa=True)


def disable_mfa(db: Session, principal: Principal, password: str) -> Issued:
    if not principal.mfa:
        raise PermissionDenied("Sign in with your second factor first", code="mfa_required")
    user = confirm_password(db, principal.user_id, password)
    user.mfa_enabled = False
    db.execute(delete(UserMfa).where(UserMfa.user_id == user.id))
    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
    revoke_sessions(db, user.id, reason="mfa_disabled", keep=principal.session_id)
    audit.record_identity(db, user.id, "mfa.disabled")
    return rotate(db, principal, mfa=False)


def verify_mfa_code(db: Session, user_id: UUID, code: str) -> bool:
    code = code.strip().lower()
    if code.isdigit():
        return _verify_totp(db, user_id, code, confirmed=True)
    used = db.execute(
        update(MfaRecoveryCode)
        .where(
            MfaRecoveryCode.user_id == user_id,
            MfaRecoveryCode.code_hash == crypto.sha256(code),
            MfaRecoveryCode.used_at.is_(None),
        )
        .values(used_at=func.now())
        .returning(MfaRecoveryCode.id)
    ).first()
    if used:
        audit.record_identity(db, user_id, "mfa.recovery_code_used")
    return used is not None


def _verify_totp(db: Session, user_id: UUID, code: str, *, confirmed: bool) -> bool:
    row = db.execute(select(UserMfa).where(UserMfa.user_id == user_id).with_for_update()).scalar_one_or_none()
    if row is None or (row.confirmed_at is not None) != confirmed:
        return False
    totp = pyotp.TOTP(crypto.decrypt(row.secret_encrypted))
    current = int(time.time()) // totp.interval
    for step in (current - 1, current, current + 1):
        # A step at or before the last accepted one is a replay.
        if (row.last_used_step is None or step > row.last_used_step) and crypto.equal(
            totp.generate_otp(step), code
        ):
            row.last_used_step = step
            return True
    return False


# --- Invitations ----------------------------------------------------------------------------------------


def invitation_hash(token: str) -> str:
    return crypto.sha256(token)


def _find_invitation(db: Session, token: str) -> tuple[Invitation, Tenant]:
    """Resolve an invitation by its token, then enter its tenant. `db` must carry the token hash."""
    invalid = NotFound("This invitation has expired or was already used", code="invalid_invitation")
    row = db.execute(
        select(Invitation.id, Invitation.tenant_id).where(Invitation.token_hash == crypto.sha256(token))
    ).one_or_none()
    if row is None:
        raise invalid
    set_context(db, tenant_id=row.tenant_id)
    invitation = db.execute(select(Invitation).where(Invitation.id == row.id).with_for_update()).scalar_one()
    tenant = db.get_one(Tenant, row.tenant_id)
    if (
        invitation.status != "pending"
        or invitation.expires_at <= _now()
        or tenant.status not in USABLE_STATUSES
    ):
        raise invalid
    return invitation, tenant


def inspect_invitation(db: Session, token: str) -> InvitationInspectOut:
    invitation, tenant = _find_invitation(db, token)
    roles = db.execute(
        select(Role.name)
        .join(InvitationRole, InvitationRole.role_id == Role.id)
        .where(InvitationRole.invitation_id == invitation.id)
        .distinct()
        .order_by(Role.name)
    ).scalars()
    account = db.execute(select(User.id).where(User.email == invitation.email)).first()
    return InvitationInspectOut(
        tenant_name=tenant.name,
        email=invitation.email,
        roles=list(roles),
        account_exists=account is not None,
    )


def accept_invitation(db: Session, body: InvitationAcceptIn, principal: Principal | None) -> UUID:
    invitation, tenant = _find_invitation(db, body.token)
    bump_authz_version(db, tenant.id)  # Locks the tenant, so parallel acceptances cannot exceed the seats.
    user = db.execute(select(User).where(User.email == invitation.email)).scalar_one_or_none()
    if user is not None:
        # A forwarded link must not add somebody else's existing account.
        if principal is None or principal.user_id != user.id:
            raise Unauthenticated(
                "Sign in as the invited address to accept", code="invitation_sign_in_required"
            )
    else:
        if not body.full_name or not body.password:
            raise Unprocessable("Name and password are required", code="account_details_required")
        # A link that was sent to this address proves control of the mailbox. A temporary password does not.
        user = User(
            id=uuid4(),
            email=invitation.email,
            full_name=body.full_name,
            password_hash=crypto.hash_password(body.password),
            email_verified_at=None if invitation.by_hand else _now(),
        )
        db.add(user)
        db.flush()

    offered = list(
        db.execute(select(InvitationRole).where(InvitationRole.invitation_id == invitation.id)).scalars()
    )
    if not offered:
        raise NotFound("This invitation has expired or was already used", code="invalid_invitation")
    membership = db.execute(
        select(Membership).where(Membership.tenant_id == tenant.id, Membership.user_id == user.id)
    ).scalar_one_or_none()
    if membership is not None and membership.status != "removed":
        raise Conflict("You already belong to this organisation", code="already_member")
    tenancy.ensure_seat(db, tenant.id, count_pending=False)
    if membership is None:
        membership = Membership(id=uuid4(), tenant_id=tenant.id, user_id=user.id, status="active")
        db.add(membership)
    else:
        membership.status = "active"
    db.flush()
    db.add_all(
        MembershipRole(
            tenant_id=tenant.id,
            membership_id=membership.id,
            role_id=r.role_id,
            scope_type=r.scope_type,
            branch_id=r.branch_id,
        )
        for r in offered
    )
    invitation.status = "accepted"
    invitation.accepted_at = _now()
    invitation.token_hash = None
    tenancy.refresh_seat_usage(db, tenant.id)
    audit.record(db, tenant.id, user.id, "invitation.accepted", target=("membership", membership.id))
    return tenant.id
