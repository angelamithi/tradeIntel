"""Outbox event handlers. Delivery is at least once, so each handler reloads state and must be repeatable."""

from collections.abc import Callable
from datetime import timedelta
from uuid import UUID

import structlog
from celery import current_app
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.db import uow
from app.core.outbox import publish
from app.domains.access.models import Invitation, InvitationRole, Membership, MembershipRole, Role
from app.domains.connections import fiscal, payments
from app.domains.documents import service as documents
from app.domains.identity.models import User
from app.domains.identity.service import create_reset_token
from app.domains.leaving.models import Closure, TenantExport
from app.domains.platform.models import SupportAccess
from app.domains.tenancy.models import USABLE_STATUSES, Tenant
from app.integrations import mail
from app.security import crypto
from app.security.authz import bump_authz_version
from app.security.permissions import OWNER

log = structlog.get_logger(__name__)


def send_invitation(tenant_id: UUID | None, payload: dict[str, str]) -> None:
    if tenant_id is None:
        raise ValueError("invitation.send needs a tenant")
    with uow("app", tenant_id=tenant_id) as db:
        tenant = db.get_one(Tenant, tenant_id)
        invitation = db.execute(
            select(Invitation).where(
                Invitation.tenant_id == tenant_id, Invitation.id == UUID(payload["invitation_id"])
            )
        ).scalar_one_or_none()
        # State may have moved on since the event was written.
        if (
            tenant.status not in USABLE_STATUSES
            or invitation is None
            or invitation.status != "pending"
            or invitation.by_hand  # Changed since. An email would end the temporary password
            or invitation.expires_at <= db.execute(select(func.now())).scalar_one()
        ):
            log.info("invitation_skipped")
            return
        token = crypto.new_token()
        invitation.token_hash = crypto.sha256(token)
        invitation.sent_at = func.now()
        email, tenant_name, expires = invitation.email, tenant.name, invitation.expires_at
    # Commit first: a link must not arrive before it works. If sending fails, the retry makes a new link.
    # The token is in the fragment, which browsers do not send to servers or in Referer.
    link = f"{get_settings().public_web_url}/accept-invitation#token={token}"
    mail.get_mailer().send(
        mail.build(
            email,
            f"Join {tenant_name} on TradeIntel",
            f"Hello,\n\nYou have been invited to join {tenant_name} on TradeIntel.\n\n"
            f"Open this link to accept:\n{link}\n\n"
            f"It works once and expires on {expires:%d %B %Y at %H:%M} UTC.\n"
            "If you did not expect this, you can ignore it.\n",
        )
    )


def renew_owner_invitation(tenant_id: UUID | None, _: dict[str, str]) -> None:
    """Point the owner's invitation at the tenant's contact address and send it again.

    The check here is the one that counts. It runs inside the tenant and refuses as soon as anyone has ever
    joined, so the platform cannot use this event to invite itself into a tenant in use.
    """
    if tenant_id is None:
        raise ValueError("owner_invitation.renew needs a tenant")
    with uow("app", tenant_id=tenant_id) as db:
        bump_authz_version(db, tenant_id)
        tenant = db.get_one(Tenant, tenant_id)
        joined = db.execute(select(Membership.id).where(Membership.tenant_id == tenant_id).limit(1)).first()
        invitation = db.execute(
            select(Invitation)
            .join(InvitationRole, InvitationRole.invitation_id == Invitation.id)
            .join(Role, Role.id == InvitationRole.role_id)
            .where(Invitation.tenant_id == tenant_id, Role.system_key == OWNER)
        ).scalar_one_or_none()
        if joined or invitation is None:
            log.warning("owner_invitation_renewal_refused")
            return
        invitation.email = tenant.contact_email
        invitation.status = "pending"
        invitation.token_hash = invitation.sent_at = None
        invitation.by_hand = False
        invitation.expires_at = func.now() + timedelta(hours=get_settings().invitation_ttl_hours)
        publish(db, "invitation.send", tenant_id, invitation_id=invitation.id)


def send_password_reset(_: UUID | None, payload: dict[str, str]) -> None:
    with uow("auth") as db:
        user = db.get(User, UUID(payload["user_id"]))
        if user is None or not user.is_active:
            return
        email, token = create_reset_token(db, user.id)
    link = f"{get_settings().public_web_url}/reset-password#token={token}"
    mail.get_mailer().send(
        mail.build(
            email,
            "Reset your TradeIntel password",
            f"Hello,\n\nOpen this link to choose a new password:\n{link}\n\n"
            f"It works once and expires in {get_settings().password_reset_ttl_minutes} minutes.\n"
            "If you did not ask for this, you can ignore it. Your password has not changed.\n",
        )
    )


def run_ai_request(tenant_id: UUID | None, payload: dict[str, str]) -> None:
    """Hand over to the AI queue, so that a slow model never holds up invitations and password links."""
    current_app.send_task("ai.run", args=[str(tenant_id), payload["request_id"]], queue="ai", expires=600)


def check_document(tenant_id: UUID | None, payload: dict[str, str]) -> None:
    if tenant_id is None:
        raise ValueError("document.check needs a tenant")
    documents.check_document(tenant_id, UUID(payload["document_id"]))


def submit_fiscal(tenant_id: UUID | None, payload: dict[str, str]) -> None:
    if tenant_id is None:
        raise ValueError("fiscal.submit needs a tenant")
    fiscal.submit(tenant_id, UUID(payload["submission_id"]))


def handle_payment_notice(tenant_id: UUID | None, payload: dict[str, str]) -> None:
    if tenant_id is None:
        raise ValueError("payment.notice needs a tenant")
    payments.handle(tenant_id, UUID(payload["notice_id"]))


def _owners(tenant_id: UUID, *, only: UUID | None = None) -> tuple[str, list[str]]:
    """(name of the organisation, addresses of its owners), or of one member."""
    with uow("app", tenant_id=tenant_id) as db:
        stmt = (
            select(User.email)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.tenant_id == tenant_id, Membership.status == "active", User.is_active)
        )
        if only:
            stmt = stmt.where(User.id == only)
        else:
            stmt = (
                stmt.join(MembershipRole, MembershipRole.membership_id == Membership.id)
                .join(Role, Role.id == MembershipRole.role_id)
                .where(Role.system_key == OWNER)
            )
        return db.get_one(Tenant, tenant_id).name, sorted(set(db.execute(stmt).scalars()))


def _tell(addresses: list[str], subject: str, text: str) -> None:
    """One mail each, so that nobody learns the address of another."""
    for address in addresses:
        mail.get_mailer().send(mail.build(address, subject, text))


def support_requested(tenant_id: UUID | None, payload: dict[str, str]) -> None:
    if tenant_id is None:
        raise ValueError("support.requested needs a tenant")
    with uow("app", tenant_id=tenant_id) as db:
        row = db.get(SupportAccess, UUID(payload["access_id"]))
        if row is None or row.status != "requested":
            return
        who, hours = row.user_name, row.hours
    name, owners = _owners(tenant_id)
    _tell(
        owners,
        f"TradeIntel support asks to look into {name}",
        f"Hello,\n\n{who} from TradeIntel support asks to look at some records of {name} for {hours} hours.\n"
        f"Nothing is visible until you allow it. Read the reason and decide here:\n"
        f"{get_settings().public_web_url}/settings?tab=support\n\n"
        "If you did not expect this, refuse it. We never ask for your password.\n",
    )


def export_requested(tenant_id: UUID | None, payload: dict[str, str]) -> None:
    """Hand over to a worker of its own, because a large copy takes longer than anything else."""
    current_app.send_task("leaving.export", args=[str(tenant_id), payload["export_id"]], queue="slow")


def export_ready(tenant_id: UUID | None, payload: dict[str, str]) -> None:
    if tenant_id is None:
        raise ValueError("export.ready needs a tenant")
    with uow("app", tenant_id=tenant_id) as db:
        row = db.get(TenantExport, UUID(payload["export_id"]))
        if row is None or row.status != "ready" or row.expires_at is None:
            return
        requester, until = row.requested_by, row.expires_at
    name, people = _owners(tenant_id, only=requester)
    _tell(
        people,
        f"The copy of {name} is ready",
        f"Hello,\n\nThe copy of the records of {name} can be downloaded until {until:%d %B %Y}:\n"
        f"{get_settings().public_web_url}/leaving\n\n"
        "You have to be signed in. It holds personal data and prices.\n",
    )


def closure_requested(tenant_id: UUID | None, _: dict[str, str]) -> None:
    if tenant_id is None:
        raise ValueError("closure.requested needs a tenant")
    with uow("app", tenant_id=tenant_id) as db:
        row = db.get(Closure, tenant_id)
        if row is None or row.status != "requested":
            return
        closes, erases = row.closes_at, row.erase_after
    name, owners = _owners(tenant_id)
    _tell(
        owners,
        f"{name} will be closed on {closes:%d %B %Y}",
        f"Hello,\n\nAn owner asked to close {name} on TradeIntel. It works until {closes:%d %B %Y}. "
        f"Its records can be erased from {erases:%d %B %Y} on. Take a copy before, or stop this:\n"
        f"{get_settings().public_web_url}/leaving\n",
    )


HANDLERS: dict[str, Callable[[UUID | None, dict[str, str]], None]] = {
    "invitation.send": send_invitation,
    "owner_invitation.renew": renew_owner_invitation,
    "password_reset.requested": send_password_reset,
    "ai.requested": run_ai_request,
    "document.check": check_document,
    "fiscal.submit": submit_fiscal,
    "payment.notice": handle_payment_notice,
    "support.requested": support_requested,
    "export.requested": export_requested,
    "export.ready": export_ready,
    "closure.requested": closure_requested,
}
