"""Erases a closed organisation. Only the command line does this, with the migration role.

No role of the running software can delete a journal, an invoice or an audit trail, and that must stay so. The
policies of migration 0019 let the owner of the tables see one organisation while `app.erase_tenant` names it.
"""

from uuid import UUID, uuid4

from sqlalchemy import Connection, Table, delete, func, select, text, update

from app import models  # noqa: F401
from app.core.db import Base
from app.domains.access.models import Membership
from app.domains.identity.models import User, UserSession
from app.domains.leaving.models import Closure
from app.domains.platform.models import PlatformAdmin
from app.domains.tenancy.models import Tenant

# Our own papers about the organisation, and the row that says that it was erased.
NO_PASSWORD = "!"  # noqa: S105  # nosec B105
KEPT = {"charges", "closures", "subscriptions"}


class NotAllowed(Exception):
    pass


def tables() -> list[Table]:
    """Children before parents."""
    return [t for t in reversed(Base.metadata.sorted_tables) if "tenant_id" in t.c and t.name not in KEPT]


def erase(conn: Connection, slug: str) -> dict[str, int]:
    """Everything or nothing: `conn` is one transaction."""
    # Before anything is known, only this role may look for the organisation by its short name.
    conn.execute(text("SELECT set_config('app.erase_slug', :s, true)"), {"s": slug})
    tenant_id: UUID | None = conn.execute(select(Tenant.id).where(Tenant.slug == slug)).scalar_one_or_none()
    if tenant_id is None:
        raise NotAllowed("No such organisation")
    conn.execute(text("SELECT set_config('app.erase_tenant', :t, true)"), {"t": str(tenant_id)})
    status, due, hold = conn.execute(
        select(Closure.status, Closure.erase_after <= func.now(), Closure.hold_reason).where(
            Closure.tenant_id == tenant_id
        )
    ).one_or_none() or ("open", False, None)
    if status != "closed":
        raise NotAllowed(f"The organisation is not closed ({status})")
    if hold:
        raise NotAllowed(f"Erasing is on hold: {hold}")
    if not due:
        raise NotAllowed("Its records are still kept, see erase_after")
    people = list(conn.execute(select(Membership.user_id).where(Membership.tenant_id == tenant_id)).scalars())
    done = {}
    for table in tables():
        found = conn.execute(delete(table).where(table.c.tenant_id == tenant_id)).rowcount
        if found:
            done[table.name] = found
    conn.execute(
        update(UserSession).where(UserSession.active_tenant_id == tenant_id).values(active_tenant_id=None)
    )
    conn.execute(
        update(Tenant)
        .where(Tenant.id == tenant_id)
        .values(
            name="Erased organisation",
            contact_email="",
            status_reason=None,
            slug=f"erased-{uuid4().hex[:12]}",
        )
    )
    conn.execute(
        update(Closure)
        .where(Closure.tenant_id == tenant_id)
        .values(status="erased", erased_at=func.now(), reason="Erased", requested_by=None)
    )
    done["users"] = _erase_people(conn, people)
    return done


def _erase_people(conn: Connection, people: list[UUID]) -> int:
    """Accounts that nobody else uses. A person who also works elsewhere keeps the account."""
    count = 0
    for user_id in people:
        conn.execute(text("SELECT set_config('app.erase_user', :u, true)"), {"u": str(user_id)})
        others = conn.execute(
            select(func.count()).select_from(Membership).where(Membership.user_id == user_id)
        ).scalar_one()
        admin = conn.execute(select(PlatformAdmin.user_id).where(PlatformAdmin.user_id == user_id)).first()
        if others or admin:
            continue
        for table in ("user_mfa", "mfa_recovery_codes", "password_reset_tokens", "sessions"):
            conn.execute(delete(Base.metadata.tables[table]).where(text("user_id = :u")), {"u": user_id})
        conn.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                email=f"erased-{user_id}@erased.invalid", full_name="Erased person",
                password_hash=NO_PASSWORD,
                is_active=False, mfa_enabled=False,
            )
        )  # fmt: skip
        count += 1
    return count
