"""What the control centre and the alerts look at. No names of organisations, no content of any record."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ai.models import AiUsage
from app.core import redis
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound
from app.core.outbox import OutboxEvent
from app.domains.audit import service as audit
from app.domains.leaving.models import Closure
from app.domains.platform.models import SystemCheck
from app.domains.platform.schemas import CheckOut, DeadEvent, HealthOut
from app.domains.tenancy.models import Tenant, UsageCounter

# How old the last success may be. A check that never happened is late from the start.
EXPECTED: dict[str, timedelta] = {
    "worker": timedelta(minutes=5),
    "slow_worker": timedelta(minutes=5),
    "ai_worker": timedelta(minutes=5),
    "backup_full": timedelta(days=8),
    "backup": timedelta(hours=26),
    "wal_archive": timedelta(minutes=15),
    "restore_test": timedelta(days=35),
}


def beat(db: Session, name: str) -> None:
    """`db` is a ti_worker session."""
    values = {"ok_at": datetime.now(UTC)}
    db.execute(
        insert(SystemCheck)
        .values(name=name, **values)
        .on_conflict_do_update(index_elements=["name"], set_=values)
    )


def _archived(db: Session) -> datetime | None:
    """When the last piece of the database log was put away. None if that is not set up."""
    at: datetime | None = db.execute(text("SELECT last_archived_time FROM pg_stat_archiver")).scalar_one()
    return at


def checks(db: Session) -> list[CheckOut]:
    known = {c.name: c.ok_at for c in db.execute(select(SystemCheck)).scalars()}
    if archived := _archived(db):
        known["wal_archive"] = archived
    now = datetime.now(UTC)
    out = []
    for name, limit in EXPECTED.items():
        if name == "ai_worker" and get_settings().ai_provider == "off":
            continue
        at = known.get(name)
        out.append(CheckOut(name=name, ok_at=at, late=at is None or now - at > limit))
    return out


def queue(db: Session) -> tuple[int, int, datetime | None]:
    """(waiting, given up, oldest that is due)"""
    due = OutboxEvent.status.in_(("pending", "processing"))
    waiting, dead, oldest = db.execute(
        select(
            func.count().filter(due),
            func.count().filter(OutboxEvent.status == "dead"),
            func.min(OutboxEvent.available_at).filter(due, OutboxEvent.available_at <= func.now()),
        ).where(OutboxEvent.status != "done")
    ).one()
    return waiting, dead, oldest


def _redis(client: object) -> bool:
    try:
        return bool(client.ping())  # type: ignore[attr-defined]
    except Exception:
        return False


def _tokens(db: Session) -> int:
    month = datetime.now(UTC).date().replace(day=1)
    used = select(func.coalesce(func.sum(AiUsage.tokens), 0)).where(AiUsage.month == month)
    return int(db.execute(used).scalar_one())


def overview(db: Session) -> HealthOut:
    waiting, dead, oldest = queue(db)
    usage = {
        m: int(v)
        for m, v in db.execute(
            select(UsageCounter.metric, func.sum(UsageCounter.value)).group_by(UsageCounter.metric)
        )
    }
    size = db.execute(select(func.pg_database_size(func.current_database()))).scalar_one()
    return HealthOut(
        release=get_settings().release,
        tenants_by_status={
            s: n for s, n in db.execute(select(Tenant.status, func.count()).group_by(Tenant.status))
        },
        active_members=usage.get("active_members", 0),
        file_bytes=usage.get("photo_bytes", 0),
        ai_tokens=_tokens(db),
        database_bytes=size,
        redis_state=_redis(redis.state()),
        redis_cache=_redis(redis.cache()),
        queue_waiting=waiting,
        queue_dead=dead,
        queue_oldest=oldest,
        checks=checks(db),
    )


def dead_events(db: Session) -> list[DeadEvent]:
    rows = db.execute(
        select(
            OutboxEvent.id, OutboxEvent.event_type, OutboxEvent.attempts, OutboxEvent.last_error,
            OutboxEvent.created_at,
        )
        .where(OutboxEvent.status == "dead")
        .order_by(OutboxEvent.created_at.desc())
        .limit(100)
    )  # fmt: skip
    return [DeadEvent(id=i, event_type=t, attempts=a, last_error=e, created_at=c) for i, t, a, e, c in rows]


def retry_event(db: Session, actor: UUID, event_id: UUID) -> None:
    status = db.execute(select(OutboxEvent.status).where(OutboxEvent.id == event_id)).scalar_one_or_none()
    if status is None:
        raise NotFound("Event not found", code="event_not_found")
    changed = db.execute(
        update(OutboxEvent)
        .where(OutboxEvent.id == event_id, OutboxEvent.status == "dead")
        .values(status="pending", attempts=0, available_at=func.now())
        .returning(OutboxEvent.id)
        .execution_options(synchronize_session=False)
    ).first()
    if changed is None:
        raise Conflict("This event is not waiting for a retry", code="invalid_transition")
    audit.record_platform(db, actor, "event.retried", target=("event", event_id))


def gauges(db: Session) -> dict[str, tuple[str, dict[str, float]]]:
    """For Prometheus: what is so at this moment, and no counter of a process can know."""
    waiting, dead, oldest = queue(db)
    now = datetime.now(UTC)
    age = (now - oldest).total_seconds() if oldest else 0.0
    rows = checks(db)
    status = {s: float(n) for s, n in db.execute(select(Tenant.status, func.count()).group_by(Tenant.status))}
    failed = db.execute(select(func.count()).where(Closure.status == "closed", Closure.erase_after <= now))
    return {
        "ti_up": (
            "1 if it answers",
            {"database": 1.0, "redis_state": _redis(redis.state()), "redis_cache": _redis(redis.cache())},
        ),
        "ti_queue_events": ("Events in the outbox", {"waiting": waiting, "dead": dead}),
        "ti_queue_oldest_seconds": ("Age of the oldest event that is due", {"outbox": age}),
        "ti_check_late": ("1 if it did not happen in time", {c.name: float(c.late) for c in rows}),
        "ti_check_age_seconds": (
            "Since it last worked",
            {c.name: (now - c.ok_at).total_seconds() for c in rows if c.ok_at},
        ),
        "ti_ai_tokens": ("Used by the assistant this month", {"all": float(_tokens(db))}),
        "ti_release": ("Which release answers", {get_settings().release: 1.0}),
        "ti_tenants": ("Organisations", status),
        "ti_erasures_due": ("Closed organisations whose records may be erased", {"all": failed.scalar_one()}),
    }
