"""Results that took long are kept for a minute, so that opening a page again does not work them out again.
Fast ones are never kept: figures are live for all but very large organisations.
"""

import time
from collections.abc import Callable

from pydantic import BaseModel

from app.core import redis
from app.security.authz import TenantContext

SLOW_SECONDS, KEEP_SECONDS = 0.5, 60


def keep[T: BaseModel](ctx: TenantContext, name: str, model: type[T], work_out: Callable[[], T]) -> T:
    """`name` holds everything that the result depends on, except for the person and the organisation."""
    # The access version is part of the key, so a change of rights is never answered from before it.
    key = f"tenant:{ctx.tenant_id}:user:{ctx.user_id}:slow:{ctx.tenant.authz_version}:{name}"
    if raw := redis.cache_get(key):
        return model.model_validate_json(raw)
    started = time.perf_counter()
    result = work_out()
    if time.perf_counter() - started > SLOW_SECONDS:
        redis.cache_set(key, result.model_dump_json(), KEEP_SECONDS)
    return result
