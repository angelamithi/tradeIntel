import logging
import sys
import traceback
from collections.abc import MutableMapping
from typing import Any

import structlog

from app.core import telemetry
from app.core.context import correlation_id

_SENSITIVE = ("password", "token", "secret", "authorization", "cookie", "code", "email", "phone")


def _add_correlation(_: Any, __: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    if cid := correlation_id.get():
        event["correlation_id"] = cid
    if trace := telemetry.trace_id():
        event["trace_id"] = trace
    return event


def _redact(_: Any, __: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    for key in event:
        if key not in ("event", "error_code", "status_code") and any(s in key.lower() for s in _SENSITIVE):
            event[key] = "[redacted]"
    return event


def _safe_exception(_: Any, __: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """Log where an error happened and its type, never its message.

    PostgreSQL and library messages quote the failing row or input, which can be personal data.
    """
    info = event.pop("exc_info", None)
    exc = sys.exc_info()[1] if info is True else info
    if not isinstance(exc, BaseException):
        return event
    chain: list[str] = []
    seen: BaseException | None = exc
    while seen is not None and len(chain) < 5:
        chain.append(type(seen).__name__)
        seen = seen.__cause__ or seen.__context__
    frames = traceback.extract_tb(exc.__traceback__)[-12:]
    event["exception"] = " <- ".join(chain)
    event["stack"] = [f"{f.filename.rpartition('/')[2]}:{f.lineno} {f.name}" for f in frames]
    return event


def configure_logging(level: str) -> None:
    logging.basicConfig(stream=sys.stdout, level=level, format="%(message)s", force=True)
    # Uvicorn's access log would record query strings; our middleware logs the route template instead.
    logging.getLogger("uvicorn.access").disabled = True
    structlog.configure(
        processors=[
            structlog.stdlib.add_log_level,
            _add_correlation,
            _redact,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _safe_exception,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level)),
        # One write for a line with its end. PrintLogger makes two, and lines of two processes were glued.
        logger_factory=structlog.WriteLoggerFactory(),
        cache_logger_on_first_use=False,
    )
