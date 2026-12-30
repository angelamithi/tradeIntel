"""Metrics and traces. Neither may hold a name, an address, an ID of a person or organisation, or a value from
a form: whoever runs the monitoring does not need them, and it keeps things for longer than we do.
"""

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

import structlog
from opentelemetry import trace
from prometheus_client import (
    REGISTRY,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
    start_http_server,
)
from prometheus_client.metrics_core import GaugeMetricFamily
from prometheus_client.multiprocess import MultiProcessCollector
from sqlalchemy import Engine, event

from app.core.config import get_settings

log = structlog.get_logger(__name__)
State = dict[str, tuple[str, dict[str, float]]]

SECURITY = Counter("ti_security_events_total", "Refusals and failures in the audit trail", ["action", "code"])
TASKS = Counter("ti_tasks_total", "Finished background tasks", ["task", "state"])
TASK_SECONDS = Histogram(
    "ti_task_seconds",
    "Duration of background tasks",
    ["task"],
    buckets=(0.1, 0.5, 1, 5, 15, 60, 200, 1000, 7200),
)


def _registry() -> CollectorRegistry:
    """With several processes, the sum over all of them. Otherwise each scrape would show another one."""
    if not os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        return REGISTRY
    registry = CollectorRegistry()
    MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
    return registry


class _Now:
    """Looked up for this answer. A `Gauge` would leave a file behind for each process."""

    def __init__(self, state: State) -> None:
        self.state = state

    def collect(self) -> Iterator[GaugeMetricFamily]:
        for name, (about, values) in self.state.items():
            family = GaugeMetricFamily(name, about, labels=["name"])
            for label, value in values.items():
                family.add_metric([label], value)
            yield family


def exposition(state: State) -> bytes:
    """What this service counted, and `state`: {metric: (help, {label: value})} looked up just now."""
    now = CollectorRegistry()
    now.register(_Now(state))
    return generate_latest(_registry()) + generate_latest(now)


def serve(port: int) -> None:
    """For workers, which answer no other requests. Only on the private network."""
    start_http_server(port, registry=_registry())


# --- Traces ---------------------------------------------------------------------------------------------

_lock = threading.Lock()


@lru_cache
def _tracer() -> trace.Tracer | None:
    """None unless a collector is configured, so that nothing is spent on spans that nobody reads."""
    settings = get_settings()
    if not settings.otlp_endpoint:
        return None
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

    provider = TracerProvider(
        resource=Resource.create(
            {"service.name": os.environ.get("TI_SERVICE", "api"), "deployment.environment.name": settings.env}
        ),
        sampler=ParentBased(TraceIdRatioBased(settings.trace_ratio)),
    )
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(f"{settings.otlp_endpoint}/v1/traces")))
    return provider.get_tracer("tradeintel")


@contextmanager
def span(name: str, **attributes: str | int) -> Iterator[trace.Span | None]:
    """Attributes are for routes, codes and kinds only. The text of an error is never recorded."""
    with _lock:  # Two first requests must not start two exporters
        tracer = _tracer()
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span(
        name, attributes=attributes, record_exception=False, set_status_on_exception=False
    ) as current:
        try:
            yield current
        except Exception as exc:
            current.set_status(trace.StatusCode.ERROR, type(exc).__name__)
            raise


def trace_id() -> str | None:
    context = trace.get_current_span().get_span_context()
    return f"{context.trace_id:032x}" if context.is_valid else None


def watch_queries(engine: Engine, plane: str) -> None:
    """One span for each statement: its text with placeholders, never the values."""
    if not get_settings().otlp_endpoint:
        return

    def before(_: Any, __: Any, statement: str, ___: Any, context: Any, ____: Any) -> None:
        if trace.get_current_span().is_recording():
            context._ti_span = span(f"db {statement.split(None, 1)[0].lower()}", **{
                "db.system.name": "postgresql", "db.query.text": statement[:500], "ti.plane": plane,
            })  # fmt: skip
            context._ti_span.__enter__()

    def after(_: Any, __: Any, ___: str, ____: Any, context: Any, _____: Any) -> None:
        if current := getattr(context, "_ti_span", None):
            context._ti_span = None
            current.__exit__(None, None, None)

    def failed(context: Any) -> None:
        execution = context.execution_context
        if current := getattr(execution, "_ti_span", None):
            execution._ti_span = None
            current.__exit__(None, None, None)

    event.listen(engine, "before_cursor_execute", before)
    event.listen(engine, "after_cursor_execute", after)
    event.listen(engine, "handle_error", failed)
