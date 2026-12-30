"""Database planes and the unit of work.

Tenant context is set with set_config(..., is_local => true), so it lasts for one transaction only. That is
what makes PgBouncer transaction pooling safe.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from uuid import UUID, uuid4

from sqlalchemy import DateTime, MetaData, create_engine, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from app.core import telemetry
from app.core.config import Plane, get_settings
from app.core.errors import AppError


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    # Several roles may insert but not select, so inserts must not rely on RETURNING.
    __mapper_args__ = {"eager_defaults": False}


class UuidPk:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


@lru_cache
def get_sessionmaker(plane: Plane) -> sessionmaker[Session]:
    settings = get_settings()
    engine = create_engine(
        settings.database_url(plane),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        pool_timeout=5,
        hide_parameters=True,  # Bound values can be personal data or password hashes.
        # Server-side prepared statements do not survive PgBouncer transaction pooling.
        connect_args={"prepare_threshold": None, "client_encoding": "utf8", "connect_timeout": 5},
    )
    telemetry.watch_queries(engine, plane)
    return sessionmaker(engine, expire_on_commit=False)


def set_context(
    db: Session,
    *,
    tenant_id: UUID | None = None,
    user_id: UUID | None = None,
    invitation_hash: str | None = None,
) -> None:
    """Replace the whole RLS context for the current transaction."""
    db.execute(
        text(
            "SELECT set_config('app.tenant_id', :t, true), set_config('app.user_id', :u, true),"
            " set_config('app.invitation_hash', :i, true), set_config('statement_timeout', :ms, true),"
            " set_config('lock_timeout', '5s', true)"
        ),
        {
            "t": str(tenant_id or ""),
            "u": str(user_id or ""),
            "i": invitation_hash or "",
            "ms": str(get_settings().db_statement_timeout_ms),
        },
    )


@contextmanager
def uow(
    plane: Plane,
    *,
    tenant_id: UUID | None = None,
    user_id: UUID | None = None,
    invitation_hash: str | None = None,
) -> Iterator[Session]:
    """One transaction in one plane. Commits on success, rolls back on any error."""
    with get_sessionmaker(plane)() as db:
        try:
            set_context(db, tenant_id=tenant_id, user_id=user_id, invitation_hash=invitation_hash)
            yield db
            db.commit()
        except AppError as exc:
            if exc.commit:
                db.commit()
            else:
                db.rollback()
            raise
        except BaseException:
            db.rollback()
            raise


def ping() -> None:
    with get_sessionmaker("app")() as db:
        db.execute(text("SELECT 1"))


def dispose_engines() -> None:
    planes: tuple[Plane, ...] = ("auth", "app", "platform", "worker")
    for plane in planes:
        bind = get_sessionmaker(plane).kw["bind"]
        bind.dispose()
    get_sessionmaker.cache_clear()
