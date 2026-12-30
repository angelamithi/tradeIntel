"""Context must not survive on a pooled server connection."""

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import get_sessionmaker, uow


def test_suite_runs_through_the_pooler():
    assert get_settings().db_port in (56432, 6432)


def test_context_is_gone_on_the_same_server_connection(a):
    """Server-side pids prove that a PostgreSQL connection was reused, not just that a new one was clean."""
    used = set()
    for _ in range(5):
        with uow("app", tenant_id=a.tenant_id) as db:
            used.add(db.execute(text("SELECT pg_backend_pid()")).scalar())
    reused = 0
    for _ in range(20):
        with get_sessionmaker("app")() as db:
            pid, tenant, rows = db.execute(
                text("SELECT pg_backend_pid(), app.current_tenant_id(), (SELECT count(*) FROM roles)")
            ).one()
            assert tenant is None and rows == 0
            reused += pid in used
    assert reused > 0


def test_context_is_gone_after_rollback(a):
    for _ in range(5):
        try:
            with uow("app", tenant_id=a.tenant_id):
                raise RuntimeError
        except RuntimeError:
            pass
    with get_sessionmaker("app")() as db:
        assert db.execute(text("SELECT count(*) FROM roles")).scalar() == 0


def test_interleaved_tenants_under_load(a, b):
    def probe(i: int) -> bool:
        world = a if i % 2 else b
        with uow("app", tenant_id=world.tenant_id) as db:
            first = db.execute(text("SELECT DISTINCT tenant_id FROM roles")).scalars().all()
            db.execute(text("SELECT pg_sleep(0.002)"))
            second = db.execute(text("SELECT DISTINCT tenant_id FROM memberships")).scalars().all()
        return first == second == [world.tenant_id]

    with ThreadPoolExecutor(12) as pool:
        assert all(pool.map(probe, range(400)))
