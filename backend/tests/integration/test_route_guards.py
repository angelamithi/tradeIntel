"""Every route must declare a guard. A new endpoint without one fails here."""

import re
from uuid import uuid4

from fastapi.routing import APIRoute

from app.api.deps import _platform, get_principal
from app.main import app
from app.security.permissions import ALL_CODES
from tests.integration.helpers import ORIGIN, Api

PUBLIC = {
    "/health/live",
    "/health/ready",
    "/internal/metrics",
    "/api/v1/webhooks/payments/{tenant_id}/{connection_id}",  # Signed, see test_connections.py
    "/api/v1/auth/login",
    "/api/v1/auth/mfa/verify",
    "/api/v1/auth/refresh",
    "/api/v1/auth/password/forgot",
    "/api/v1/auth/password/reset",
    "/api/v1/auth/invitations/inspect",
    "/api/v1/auth/invitations/accept",
}


# What a field marketer may call. Anything new must be added here on purpose.
MARKETER_MAY = {
    ("GET", f"/api/v1/{p}")
    for p in (
        "tenants/current", "branches", "units", "categories", "brands", "products", "products/{product_id}",
        "variants", "exchange-rates", "customers", "customers/{customer_id}", "follow-ups", "surveys",
        "surveys/{survey_id}", "photos/{photo_id}", "field-data",
        "dashboard", "documents", "documents/{document_id}/content",
        "privacy/notices",
    )
} | {
    ("POST", "/api/v1/customers"),
    ("PATCH", "/api/v1/customers/{customer_id}"),
    ("PUT", "/api/v1/customers/{customer_id}/contacts"),
    ("POST", "/api/v1/follow-ups"),
    ("POST", "/api/v1/follow-ups/{follow_up_id}/finish"),
    ("POST", "/api/v1/surveys/submit"),
    ("PUT", "/api/v1/surveys/{survey_id}/photos/{photo_id}"),
    ("DELETE", "/api/v1/surveys/{survey_id}/photos/{photo_id}"),
}  # fmt: skip


def _walk(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        else:
            # FastAPI wraps included routers. If this ever stops finding them, the ALL_CODES check fails.
            nested = getattr(route, "original_router", None)
            yield from _walk(nested.routes if nested else [])


def _calls(dependant):
    for d in dependant.dependencies:
        yield d.call
        yield from _calls(d)


def _operations():
    for path, item in app.openapi()["paths"].items():
        for method in item:
            yield method.upper(), path


def test_every_operation_refuses_anonymous_requests():
    """Behavioural check over the published contract, independent of how guards are wired."""
    api = Api()
    checked = 0
    for method, path in _operations():
        if path in PUBLIC:
            continue
        url = re.sub(r"\{\w+\}", str(uuid4()), path)
        r = api.http.request(method, url, json={}, headers={"Origin": ORIGIN})
        assert r.status_code == 401, f"{method} {path} answered {r.status_code}"
        checked += 1
    assert checked >= 40


def test_marketer_is_refused_everywhere_except_known_reads(a):
    """A low-privilege member gets 403 from every tenant and platform operation outside a short list."""
    api = a.api(a.member("field_marketer"))
    allowed = MARKETER_MAY
    refused = 0
    for method, path in _operations():
        if path in PUBLIC or path.startswith("/api/v1/auth") or (method, path) in allowed:
            continue
        r = api.http.request(
            method,
            re.sub(r"\{\w+\}", str(uuid4()), path),
            json={},
            headers={"Origin": ORIGIN, "X-CSRF-Token": api.csrf},
        )
        assert r.status_code == 403, f"{method} {path} answered {r.status_code}"
        refused += 1
    assert refused >= 25


def test_every_permission_is_enforced_by_a_route():
    used, plain = set(), []
    routes = list(_walk(app.routes))
    for route in routes:
        calls = list(_calls(route.dependant))
        permissions = {p for c in calls for p in getattr(c, "permissions", ())}
        used |= permissions
        if not permissions and _platform not in calls and get_principal not in calls:
            plain.append(route.path)
    # Checked inside a service, because it depends on the quantities. test_over_receipt_needs_right_and_reason
    assert used | {"purchase:over_receive"} == ALL_CODES
    assert {p if p.startswith(("/health", "/internal")) else f"/api/v1{p}" for p in plain} == PUBLIC
