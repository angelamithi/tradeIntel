"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST
from sqlalchemy.exc import DataError, IntegrityError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import Response

from app import models  # noqa: F401  (registers every table)
from app.ai.routes import router as ai_router
from app.core import db as database
from app.core import redis, telemetry
from app.core.config import get_settings
from app.core.context import correlation_id
from app.core.errors import AppError, PermissionDenied
from app.core.logging import configure_logging
from app.core.middleware import RequestMiddleware
from app.domains.access.routes import router as access_router
from app.domains.accounting.routes import router as accounting_router
from app.domains.audit import service as audit
from app.domains.audit.routes import router as audit_router
from app.domains.catalogue.routes import router as catalogue_router
from app.domains.connections.routes import router as connections_router
from app.domains.customers.routes import router as customers_router
from app.domains.dashboard.routes import router as dashboard_router
from app.domains.documents.routes import router as documents_router
from app.domains.identity.routes import router as identity_router
from app.domains.imports.routes import router as imports_router
from app.domains.inventory.routes import router as inventory_router
from app.domains.leaving.routes import router as leaving_router
from app.domains.opportunities.routes import router as opportunities_router
from app.domains.platform import health
from app.domains.platform.routes import router as platform_router
from app.domains.privacy.routes import router as privacy_router
from app.domains.purchasing.routes import router as purchasing_router
from app.domains.quality.routes import router as quality_router
from app.domains.research.routes import router as research_router
from app.domains.sales.routes import router as sales_router
from app.domains.sourcing.routes import router as sourcing_router
from app.domains.tenancy.routes import router as tenancy_router
from app.security.sessions import Principal

log = structlog.get_logger(__name__)


def _problem(
    status: int, code: str, title: str, detail: str, headers: dict[str, str] | None = None, **extra: Any
) -> JSONResponse:
    body = {
        "type": f"urn:tradeintel:problem:{code}",
        "title": title,
        "status": status,
        "detail": detail,
        "code": code,
        "correlation_id": correlation_id.get(),
        **extra,
    }
    return JSONResponse(body, status, headers, media_type="application/problem+json")


def _audit_denial(request: Request, exc: PermissionDenied) -> None:
    """The request's transaction was rolled back, so the denial is recorded in its own."""
    principal: Principal | None = getattr(request.state, "principal", None)
    if principal is None:
        return
    route = request.scope.get("route")
    changes = {"code": exc.code, "route": getattr(route, "path", ""), "permission": exc.permission}
    # A non-member must not be able to write into a tenant's trail, so those go to the identity trail.
    outsider = exc.code in ("no_active_tenant", "not_a_member", "not_platform_admin")
    try:
        if principal.tenant_id and exc.permission and not outsider:
            with database.uow("app", tenant_id=principal.tenant_id, user_id=principal.user_id) as db:
                audit.record(
                    db,
                    principal.tenant_id,
                    principal.user_id,
                    "access.denied",
                    outcome="denied",
                    changes=changes,
                )
        else:
            with database.uow("auth", user_id=principal.user_id) as db:
                audit.record_identity(
                    db, principal.user_id, "access.denied", outcome="denied", changes=changes
                )
    except Exception:
        log.exception("denial_audit_failed")


def _register_errors(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    def app_error(request: Request, exc: AppError) -> JSONResponse:
        if isinstance(exc, PermissionDenied):
            _audit_denial(request, exc)
        return _problem(exc.status, exc.code, exc.title, exc.detail, exc.headers, **exc.extra)

    @app.exception_handler(RequestValidationError)
    def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # The submitted value is left out: it may be a password.
        errors = [
            {"field": ".".join(str(p) for p in e["loc"][1:]) or str(e["loc"][0]), "message": e["msg"]}
            for e in exc.errors()
        ]
        return _problem(422, "validation_failed", "Validation failed", "Check the fields", errors=errors)

    @app.exception_handler(HTTPException)
    def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        text = str(exc.detail)
        return _problem(exc.status_code, f"http_{exc.status_code}", text, text, dict(exc.headers or {}))

    @app.exception_handler(IntegrityError)
    def integrity_error(_: Request, exc: IntegrityError) -> JSONResponse:
        # Services check first; this catches two requests that pass the check at the same moment.
        log.warning("integrity_conflict", sqlstate=getattr(exc.orig, "sqlstate", None))
        return _problem(409, "conflict", "Conflict", "The request conflicts with existing data")

    @app.exception_handler(DataError)
    @app.exception_handler(UnicodeError)
    def unstorable(_: Request, exc: Exception) -> JSONResponse:
        """Text that PostgreSQL cannot store, such as a NUL character or half of a surrogate pair."""
        log.warning("unstorable_value", error=type(exc).__name__)
        return _problem(
            422, "invalid_value", "Invalid value", "The request contains characters that cannot be used"
        )

    @app.exception_handler(OperationalError)
    @app.exception_handler(PoolTimeout)
    def database_down(_: Request, exc: Exception) -> JSONResponse:
        log.error("database_unavailable", error=type(exc).__name__)
        return _problem(503, "service_unavailable", "Unavailable", "The service is temporarily unavailable")


def _health_router() -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/health/ready", responses={503: {"description": "A dependency is down"}})
    def ready(response: Response) -> dict[str, str]:
        """Names no dependency publicly; the log says which one failed."""
        try:
            database.ping()
            redis.state().ping()
        except Exception as exc:
            log.error("not_ready", error=type(exc).__name__)
            response.status_code = 503
            return {"status": "unavailable"}
        return {"status": "ok"}

    @router.get("/internal/metrics", include_in_schema=False)
    def metrics() -> Response:
        """Nginx does not proxy /internal, so only the private network can scrape it."""
        try:
            with database.uow("platform") as db:
                state = health.gauges(db)
        except Exception as exc:
            log.error("metrics_incomplete", error=type(exc).__name__)
            state = {"ti_up": ("1 if it answers", {"database": 0.0})}
        return Response(telemetry.exposition(state), media_type=CONTENT_TYPE_LATEST)

    return router


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    database.dispose_engines()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    public_docs = settings.env in ("development", "test")
    app = FastAPI(
        title="TradeIntel API",
        version="0.1.0",
        openapi_url="/api/v1/openapi.json" if public_docs else None,
        docs_url="/api/v1/docs" if public_docs else None,
        redoc_url=None,
        lifespan=_lifespan,
        generate_unique_id_function=lambda route: f"{(route.tags or ['root'])[0]}_{route.name}",
    )
    app.add_middleware(
        RequestMiddleware,
        max_body=settings.max_request_bytes,
        max_photo=settings.max_photo_bytes,
        max_concurrency=settings.db_pool_size + settings.db_max_overflow,
        queue_timeout=settings.queue_timeout_seconds,
    )
    # For the native app only. It has its own origin and sends bearer tokens, so cookies are not allowed here.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.native_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "X-Client-Type",
            "X-Expected-Tenant",
        ],
        max_age=600,
    )
    _register_errors(app)
    app.include_router(_health_router())
    api = APIRouter(prefix="/api/v1")
    for router in (
        identity_router,
        tenancy_router,
        access_router,
        audit_router,
        platform_router,
        catalogue_router,
        customers_router,
        research_router,
        privacy_router,
        leaving_router,
        dashboard_router,
        sales_router,
        accounting_router,
        connections_router,
        sourcing_router,
        opportunities_router,
        purchasing_router,
        imports_router,
        quality_router,
        inventory_router,
        documents_router,
        ai_router,
    ):
        api.include_router(router)
    app.include_router(api)
    return app


app = create_app()
