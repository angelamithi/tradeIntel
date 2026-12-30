"""Redis clients. State (sessions, throttles) fails closed; cache failures are tolerated."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

import redis
import structlog

from app.core.config import get_settings
from app.core.errors import ServiceUnavailable, TooManyRequests

log = structlog.get_logger(__name__)


@lru_cache
def state() -> "redis.Redis[str]":
    return redis.Redis.from_url(
        get_settings().redis_state_url.get_secret_value(),
        decode_responses=True,
        socket_timeout=2,
        socket_connect_timeout=2,
    )


@lru_cache
def cache() -> "redis.Redis[str]":
    return redis.Redis.from_url(
        get_settings().redis_cache_url.get_secret_value(),
        decode_responses=True,
        socket_timeout=0.5,
        socket_connect_timeout=0.5,
    )


@contextmanager
def fail_closed() -> Iterator[None]:
    try:
        yield
    except redis.RedisError as exc:
        log.error("redis_state_unavailable", error=type(exc).__name__)
        raise ServiceUnavailable() from exc


def cache_get(key: str) -> str | None:
    try:
        value = cache().get(key)
        return value if isinstance(value, str) else None
    except redis.RedisError:
        log.warning("redis_cache_unavailable")
        return None


def cache_set(key: str, value: str, ttl: int) -> None:
    try:
        cache().set(key, value, ex=ttl)
    except redis.RedisError:
        log.warning("redis_cache_unavailable")


def hit(key: str, *, window: int) -> int:
    """Count one event in a fixed window and return the running total."""
    with fail_closed():
        pipe = state().pipeline()
        pipe.set(key, 0, ex=window, nx=True)
        pipe.incr(key)
        return int(pipe.execute()[1])


def enforce_limit(key: str, *, limit: int, window: int) -> None:
    if hit(key, window=window) > limit:
        raise TooManyRequests(headers={"Retry-After": str(window)})
