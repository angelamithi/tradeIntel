"""Outbox relay. Claims events in one short transaction, handles them, then records the result."""

from datetime import timedelta
from uuid import UUID

import structlog
from prometheus_client import Counter
from sqlalchemy import delete, func, select, update

from app.core.context import correlation_id
from app.core.db import uow
from app.core.outbox import OutboxEvent
from app.workers.handlers import HANDLERS

log = structlog.get_logger(__name__)
MAX_ATTEMPTS = 6
LEASE = timedelta(minutes=5)
RESULTS = Counter("ti_outbox_events_total", "Outbox events handled", ["event_type", "result"])


def _claim(limit: int) -> list[OutboxEvent]:
    """SKIP LOCKED lets several relays share the queue. The lease makes events of a dead worker due again."""
    with uow("worker") as db:
        events = list(
            db.execute(
                select(OutboxEvent)
                .where(
                    OutboxEvent.status.in_(("pending", "processing")), OutboxEvent.available_at <= func.now()
                )
                .order_by(OutboxEvent.available_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            ).scalars()
        )
        now = db.execute(select(func.now())).scalar_one()
        for event in events:
            event.status = "processing"
            event.attempts += 1
            event.available_at = now + LEASE
        return events


def _finish(event_id: UUID, attempt: int, values: dict[str, object]) -> None:
    with uow("worker") as db:
        # Matching the attempt stops a slow worker from overwriting the result of a later attempt.
        db.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == event_id, OutboxEvent.attempts == attempt)
            .values(**values)
        )


def relay_once(limit: int = 20) -> int:
    events = _claim(limit)
    for event in events:
        reset = correlation_id.set(event.correlation_id)
        try:
            if event.attempts > MAX_ATTEMPTS:
                raise RuntimeError("attempts exhausted")
            HANDLERS[event.event_type](event.tenant_id, event.payload)
        except Exception as exc:
            dead = event.attempts >= MAX_ATTEMPTS
            log.exception(
                "outbox_event_failed", event_type=event.event_type, attempt=event.attempts, dead=dead
            )
            RESULTS.labels(event.event_type, "dead" if dead else "retry").inc()
            _finish(
                event.id,
                event.attempts,
                {
                    "status": "dead" if dead else "pending",
                    # The class name only: messages can contain addresses.
                    "last_error": type(exc).__name__,
                    "available_at": func.now() + timedelta(seconds=10 * 4 ** (event.attempts - 1)),
                    "finished_at": func.now() if dead else None,
                },
            )
        else:
            RESULTS.labels(event.event_type, "done").inc()
            _finish(event.id, event.attempts, {"status": "done", "finished_at": func.now()})
        finally:
            correlation_id.reset(reset)
    return len(events)


def purge_finished(days: int = 14) -> None:
    """Dead events are kept for investigation."""
    with uow("worker") as db:
        db.execute(
            delete(OutboxEvent).where(
                OutboxEvent.status == "done", OutboxEvent.finished_at < func.now() - timedelta(days=days)
            )
        )
