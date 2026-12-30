"""Phase 8: what the monitoring sees, and what it must never see."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import redis as redis_lib
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core import redis, telemetry
from app.core.config import get_settings
from tests.integration.helpers import Api, platform_admin

ROOT = Path(__file__).resolve().parents[3]


def metrics(api):
    r = api.http.get("/internal/metrics")
    assert r.status_code == 200
    return r.text


def value(body, line):
    found = re.search(rf"^{re.escape(line)} (\S+)$", body, re.M)
    return float(found.group(1)) if found else 0.0


def test_metrics_hold_state_and_refusals_but_nobody(a):
    api = a.owner()
    denied = 'ti_security_events_total{action="login.password",code=""}'
    before = value(metrics(api), denied)
    Api().post("/auth/login", {"email": a.owner_email, "password": "not-the-password-1"})
    Api().login(platform_admin()[0]).get("/customers")
    body = metrics(api)
    assert value(body, denied) == before + 1
    assert value(body, 'ti_up{name="database"}') == value(body, 'ti_up{name="redis_state"}') == 1
    assert 'ti_check_late{name="backup"} 1.0' in body and "ti_queue_oldest_seconds" in body
    for private in (a.owner_email, a.slug, str(a.tenant_id), str(a.owner_id), "@"):
        assert private not in body


def test_metrics_answer_without_a_database(a, monkeypatch):
    from app.core import db

    def gone(*_, **__):
        raise RuntimeError

    api = a.owner()
    monkeypatch.setattr(db, "uow", gone)
    assert value(metrics(api), 'ti_up{name="database"}') == 0


def test_several_processes_are_added_up(tmp_path):
    code = (
        "from app.core import telemetry as t; t.TASKS.labels('x', 'SUCCESS').inc(); "
        "print(t.exposition({'ti_up': ('h', {'database': 1.0})}).decode())"
    )
    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path / "metrics")}
    for _ in "ab":
        run = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT / "backend",
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
    assert 'ti_tasks_total{state="SUCCESS",task="x"} 2.0' in run.stdout
    assert run.stdout.count('ti_up{name="database"}') == 1 and "pid=" not in run.stdout


@pytest.fixture
def spans(monkeypatch):
    out = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(out))
    tracer = provider.get_tracer("test")
    monkeypatch.setattr(telemetry, "_tracer", lambda: tracer)
    return out


def test_a_trace_names_the_route_and_no_value(a, spans):
    api = a.owner()
    spans.clear()
    assert api.get("/customers", params={"q": "Wanjiku"}).status_code == 200
    seen = [s for s in spans.get_finished_spans() if s.name.startswith("GET")]
    assert len(seen) == 1 and "/customers" in seen[0].name
    assert "Wanjiku" not in json.dumps([[s.name, dict(s.attributes)] for s in spans.get_finished_spans()])


def test_statements_are_recorded_with_placeholders(spans, monkeypatch):
    monkeypatch.setattr(get_settings(), "otlp_endpoint", "http://localhost:4318")
    engine = create_engine(get_settings().database_url("app"))
    telemetry.watch_queries(engine, "app")
    with telemetry.span("test"), engine.connect() as conn:
        conn.execute(text("SELECT :name"), {"name": "Wanjiku"})
        with pytest.raises(DBAPIError):
            conn.execute(text("SELECT 1 / :zero"), {"zero": 0})
    done = {s.name: s for s in spans.get_finished_spans()}
    assert len([s for s in spans.get_finished_spans() if s.name == "db select"]) >= 2
    assert "Wanjiku" not in str([dict(s.attributes) for s in spans.get_finished_spans()])
    assert "test" in done, "a failed statement leaves nothing open"
    assert not trace.get_current_span().get_span_context().is_valid


def test_the_text_of_an_error_is_not_in_the_trace(spans):
    with pytest.raises(ValueError), telemetry.span("work"):
        raise ValueError("Wanjiku has 0722000111")
    span = spans.get_finished_spans()[0]
    assert span.status.description == "ValueError" and span.events == ()


# --- Redis: each user only its own ---


@pytest.mark.parametrize(
    ("user", "password", "command", "allowed"),
    [
        ("ti_app", "REDIS_STATE_PASSWORD", ("get", "session:x"), True),
        ("ti_app", "REDIS_STATE_PASSWORD", ("get", "celery:celery"), False),
        ("ti_app", "REDIS_STATE_PASSWORD", ("lpush", "celery:celery", "{}"), False),
        ("ti_app", "REDIS_STATE_PASSWORD", ("keys", "*"), False),
        ("ti_app", "REDIS_STATE_PASSWORD", ("flushall",), False),
        ("ti_app", "REDIS_STATE_PASSWORD", ("config", "get", "*"), False),
        ("ti_app", "REDIS_STATE_PASSWORD", ("eval", "return 1", "0"), False),
        ("ti_queue", "REDIS_QUEUE_PASSWORD", ("llen", "celery:celery"), True),
        ("ti_queue", "REDIS_QUEUE_PASSWORD", ("get", "session:x"), False),
        ("ti_queue", "REDIS_QUEUE_PASSWORD", ("flushdb",), False),
        ("ti_monitor", "REDIS_MONITOR_PASSWORD", ("info",), True),
        ("ti_monitor", "REDIS_MONITOR_PASSWORD", ("get", "session:x"), False),
        ("ti_monitor", "REDIS_MONITOR_PASSWORD", ("acl", "list"), False),
    ],
)
def test_redis_users(user, password, command, allowed):
    options = {k: redis.state().connection_pool.connection_kwargs[k] for k in ("host", "port", "db")}
    client = redis_lib.Redis(**options, username=user, password=os.environ[password])
    if user == "ti_monitor":
        client = redis_lib.Redis(
            host=options["host"], port=options["port"], username=user, password=os.environ[password]
        )
    if allowed:
        client.execute_command(*command)
    else:
        with pytest.raises(redis_lib.exceptions.NoPermissionError):
            client.execute_command(*command)


def test_redis_lets_nobody_in_without_a_name():
    options = {k: redis.state().connection_pool.connection_kwargs[k] for k in ("host", "port")}
    with pytest.raises(redis_lib.exceptions.AuthenticationError):
        redis_lib.Redis(**options).ping()
