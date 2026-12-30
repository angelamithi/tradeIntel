"""Celery application. Tasks take identifiers only and reload state from PostgreSQL."""

import time
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from celery import Celery
from celery.signals import setup_logging, task_postrun, task_prerun, worker_ready
from sqlalchemy import delete, func, select, text

from app import models  # noqa: F401
from app.ai.service import run_request
from app.core import telemetry
from app.core.config import get_settings
from app.core.db import uow
from app.core.logging import configure_logging
from app.domains.accounting.models import AccountingSettings
from app.domains.accounting.posting import post_new
from app.domains.identity.models import PasswordResetToken, UserSession
from app.domains.inventory.service import expire_reservations
from app.domains.leaving import export
from app.domains.leaving.service import close_due, tidy_exports
from app.domains.platform import health
from app.domains.platform.service import expire_trials
from app.domains.privacy.service import BATCH, apply_retention
from app.domains.tenancy.models import Tenant
from app.security.authz import system_context
from app.workers import outbox

log = structlog.get_logger(__name__)

_queue = get_settings().redis_queue_url
celery = Celery("tradeintel", broker=_queue.get_secret_value() if _queue else None)
celery.conf.update(
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_time_limit=240,
    task_soft_time_limit=200,
    worker_prefetch_multiplier=1,
    # Nobody can command a running worker through the queue. For the same reason workers start with
    # --without-gossip --without-mingle --without-heartbeat.
    worker_enable_remote_control=False,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 600, "global_keyprefix": "celery:"},
    timezone="UTC",
    beat_schedule={
        "relay-outbox": {"task": "outbox.relay", "schedule": 5.0, "options": {"expires": 5}},
        "retention": {"task": "privacy.retention", "schedule": 86_400.0},
        "expire-reservations": {"task": "stock.expire-reservations", "schedule": 3600.0},
        "post-journals": {"task": "accounting.post", "schedule": 60.0, "options": {"expires": 60}},
        "worker-alive": {
            "task": "health.beat",
            "schedule": 60.0,
            "args": ["worker"],
            "options": {"expires": 60},
        },
        "slow-alive": {
            "task": "health.beat",
            "schedule": 60.0,
            "args": ["slow_worker"],
            "options": {"expires": 60, "queue": "slow"},
        },
        "ai-alive": {
            "task": "health.beat",
            "schedule": 60.0,
            "args": ["ai_worker"],
            "options": {"expires": 60, "queue": "ai"},
        },
        "purge-expired": {"task": "maintenance.purge", "schedule": 3600.0},
    },
)


@setup_logging.connect
def _logging(**_: object) -> None:
    configure_logging(get_settings().log_level)


_running: dict[str, tuple[float, AbstractContextManager[object]]] = {}


@worker_ready.connect
def _metrics(**_: object) -> None:
    if port := get_settings().worker_metrics_port:
        telemetry.serve(port)


@task_prerun.connect
def _before(task_id: str, task: Any, **_: object) -> None:
    current = telemetry.span(f"task {task.name}")
    current.__enter__()
    _running[task_id] = time.perf_counter(), current


@task_postrun.connect
def _after(task_id: str, task: Any, state: str | None = None, **_: object) -> None:
    if (found := _running.pop(task_id, None)) is None:
        return
    started, current = found
    current.__exit__(None, None, None)
    telemetry.TASKS.labels(task.name, state or "unknown").inc()
    telemetry.TASK_SECONDS.labels(task.name).observe(time.perf_counter() - started)


@celery.task(name="ai.run")
def run_ai(tenant_id: str, request_id: str) -> None:
    run_request(UUID(tenant_id), UUID(request_id))


@celery.task(name="outbox.relay")
def relay() -> None:
    while outbox.relay_once(20) == 20:
        pass


@celery.task(name="privacy.retention")
def retention() -> None:
    """Apply every tenant's retention periods, also for suspended and closed tenants."""
    with uow("platform") as db:
        tenants = list(db.execute(select(Tenant.id)).scalars())
    for tenant_id in tenants:
        while True:
            with uow("app", tenant_id=tenant_id) as db:
                if max(apply_retention(db, tenant_id)) < BATCH:
                    break


@celery.task(name="stock.expire-reservations")
def expire_stock_reservations() -> None:
    """Give reserved goods back the day after their date, in the time zone of each organisation."""
    with uow("platform") as db:
        tenants = list(db.execute(select(Tenant.id, Tenant.timezone)))
    for tenant_id, zone in tenants:
        with uow("app", tenant_id=tenant_id) as db:
            expire_reservations(db, tenant_id, datetime.now(ZoneInfo(zone)).date())


@celery.task(name="accounting.post")
def post_journals() -> None:
    """New records of every organisation that keeps its books here. One that fails does not stop the
    others."""
    with uow("platform") as db:
        tenants = list(db.execute(select(Tenant.id)).scalars())
    for tenant_id in tenants:
        try:
            with uow("app", tenant_id=tenant_id) as db:
                if db.get(AccountingSettings, tenant_id) is None:
                    continue
                post_new(system_context(db, db.get_one(Tenant, tenant_id)))
        except Exception:
            log.exception("posting_failed", tenant_id=str(tenant_id))


@celery.task(name="health.beat")
def alive(name: str) -> None:
    """Shows that the scheduler sent this and that a worker of the queue took it."""
    with uow("worker") as db:
        health.beat(db, name)


# Not again after a crash or a long run: the row says whether it was started, and a person can ask again.
@celery.task(
    name="leaving.export", acks_late=False, reject_on_worker_lost=False, time_limit=7200, soft_time_limit=7000
)
def make_export(tenant_id: str, export_id: str) -> None:
    export.run(UUID(tenant_id), UUID(export_id))


@celery.task(name="maintenance.purge")
def purge() -> None:
    """Remove expired credentials and keys, and end trials. Audit events are not touched."""
    outbox.purge_finished()
    with uow("worker") as db:
        db.execute(text("DELETE FROM idempotency_records WHERE created_at < now() - interval '7 days'"))
    with uow("platform") as db:
        expire_trials(db)
        close_due(db)
        tenants = list(db.execute(select(Tenant.id)).scalars())
    for tenant_id in tenants:
        with uow("app", tenant_id=tenant_id) as db:
            tidy_exports(db, tenant_id)
    with uow("auth") as db:
        old = func.now() - timedelta(days=30)
        db.execute(delete(UserSession).where(UserSession.expires_at < old))
        db.execute(delete(PasswordResetToken).where(PasswordResetToken.expires_at < old))
