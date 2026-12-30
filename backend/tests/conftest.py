"""Test environment: real PostgreSQL through PgBouncer and real Redis, on a separate test database.

Audit tables cannot be emptied by design, so tests never clean up. Each test creates its own tenants.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_env() -> None:
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line and not line.startswith("#"):
                key, _, value = line.partition("=")
                os.environ.setdefault(key, value.strip('"'))
    base = os.environ.get("TI_DB_NAME", "tradeintel").removesuffix("_test")
    os.environ.update(
        {
            "TI_ENV": "test",
            "TI_DB_NAME": f"{base}_test",
            "TI_REDIS_STATE_URL": os.environ["TI_REDIS_STATE_URL"].rsplit("/", 1)[0] + "/1",
            "TI_REDIS_CACHE_URL": os.environ["TI_REDIS_CACHE_URL"].rsplit("/", 1)[0] + "/1",
            "TI_REDIS_QUEUE_URL": "",
            "TI_COOKIE_SECURE": "false",
            "TI_AI_PROVIDER": "off",  # Tests choose the sandbox or a hostile model themselves
            "TI_AI_API_KEY": "",
            "TI_AI_TRANSFER_REVIEWED": "false",
            "TI_ALLOWED_ORIGINS": "http://testserver",
            "TI_PUBLIC_WEB_URL": "http://testserver",
            # Cheap hashing keeps the suite fast. Production settings refuse this value.
            "TI_ARGON2_MEMORY_KIB": "1024",
            "TI_ARGON2_TIME_COST": "1",
            "TI_ARGON2_PARALLELISM": "1",
            "TI_USER_RATE_LIMIT_PER_MINUTE": "100000",
            "TI_LOG_LEVEL": "ERROR",
            "TI_MIGRATION_DATABASE_URL": os.environ["TI_MIGRATION_DATABASE_URL"].rsplit("/", 1)[0]
            + f"/{base}_test",
        }
    )


_load_env()

import pytest  # noqa: E402
import redis as redis_lib  # noqa: E402

from app.core import redis  # noqa: E402


def admin(client: "redis_lib.Redis[str]") -> "redis_lib.Redis[str]":
    """The same database as a user who may do everything. The application's own user may not."""
    options = {k: client.connection_pool.connection_kwargs[k] for k in ("host", "port", "db")}
    return redis_lib.Redis(
        **options, username="ti_admin", password=os.environ["REDIS_ADMIN_PASSWORD"], decode_responses=True
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if any("integration" in str(i.path) for i in items):
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT / "backend", check=True)


@pytest.fixture(autouse=True)
def _clean_redis(request: pytest.FixtureRequest) -> None:
    if "integration" in str(request.path):
        for client in (redis.state(), redis.cache()):
            admin(client).flushdb()


@pytest.fixture(autouse=True)
def _mail_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "mail_file_dir", str(tmp_path / "mail"))
