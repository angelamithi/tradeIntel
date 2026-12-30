"""Alembic environment. Runs as ti_owner directly against PostgreSQL, never through PgBouncer."""

import os

from alembic import context
from sqlalchemy import create_engine

from app.models import Base


def run() -> None:
    engine = create_engine(os.environ["TI_MIGRATION_DATABASE_URL"])
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            compare_type=True,
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported")
run()
