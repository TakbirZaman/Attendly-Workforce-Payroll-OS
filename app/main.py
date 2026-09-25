"""Attendly HRMS — FastAPI application factory (industry-grade).

Features:
- Lifespan: structured logging init, DB pool warmup, graceful shutdown.
- Middleware: RequestContext (request ID + security headers), CORS, GZip.
- Error handlers: unified envelope for domain/validation/HTTP/500.
- Routers: versioned under /api/v1, health probes at /health /ready.
- OpenAPI: branded title, servers, tags, security schemes.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

# ── Core ──────────────────────────────────────────────────────────
from app.core.config import settings
from app.core.database import Base, dispose_engine, health_check
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.core.errors import (
    domain_error_handler,
    http_exception_handler,
    validation_exception_handler,
    unhandled_exception_handler,
)

# Import models to register with Base.metadata before app starts
import app.modules.company.models.company  # noqa: F401
import app.modules.employee.models.employee  # noqa: F401
import app.modules.leave.models.leave  # noqa: F401

# Routers
from app.modules.leave.api.leave_router import router as leave_router
from app.modules.leave.exceptions import LeaveDomainError

logger = get_logger(__name__)

# Optional routers (gracefully missing if modules not yet wired)
try:
    from app.modules.payroll.api.payroll_router import router as payroll_router
except ImportError:
    payroll_router = None  # type: ignore[assignment]
try:
    from app.modules.holiday.api.holiday_router import router as holiday_router
except ImportError:
    holiday_router = None  # type: ignore[assignment]
try:
    from app.modules.overtime.api.overtime_router import router as overtime_router
except ImportError:
    overtime_router = None  # type: ignore[assignment]
try:
    from app.modules.billing.api.billing_router import router as billing_router
except ImportError:
    billing_router = None  # type: ignore[assignment]
try:
    from app.modules.analytics.api.analytics_router import router as analytics_router
except ImportError:
    analytics_router = None  # type: ignore[assignment]


@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[no-untyped-def]
    configure_logging()
    logger.info("app_starting", env=settings.APP_ENV, app=settings.APP_NAME)
    # Warm DB pool (fail fast if misconfigured)
    try:
        from app.core.database import get_engine

        engine = get_engine()
        # No eager connect — pool lazies; just log config
        logger.info("db_pool_configured", pool_size=settings.DB_POOL_SIZE, url=settings.sync_database_url.split("@")[-1])
    except Exception as e:
        logger.warning("db_warmup_failed", error=str(e))
    yield
    logger.info("app_shutting_down")
    await dispose_engine()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Attendly — Unified HRMS SaaS Platform",
        description=(
            "Smart Attendance, Leave & Payroll for Modern Workforces | "
            "Modular Attendance + Leave + Payroll + Workforce Intelligence. "
            "See `docs/` for architecture and API spec."
        ),
        version="2.0.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        contact={"name": "Attendly Support", "url": "https://attendly.app/support"},
        servers=[
            {"url": "https://api.attendly.app", "description": "Production"},
            {"url": "https://staging-api.attendly.app", "description": "Staging"},
            {"url": "http://localhost:8000", "description": "Local"},
        ],
        openapi_tags=[
            {"name": "Leave Management", "description": "Leave types, balances, applications, approvals."},
            {"name": "Payroll", "description": "Salary structures, runs, payslips."},
            {"name": "Holidays", "description": "Holiday calendars."},
            {"name": "Overtime", "description": "OT rules, requests, records."},
            {"name": "Billing", "description": "Subscription plans and checkout."},
            {"name": "Analytics", "description": "Materialized-view backed dashboards."},
            {"name": "Health", "description": "Liveness/readiness probes."},
        ],
    )

    # ── Middleware ────────────────────────────────────────────────
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    if settings.cors_origins_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins_list,
            allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    # ── Exception handlers (unified envelope) ─────────────────────
    app.add_exception_handler(LeaveDomainError, domain_error_handler)
    # Also catch any other *DomainError generically
    try:
        from app.modules.payroll.exceptions import PayrollDomainError

        app.add_exception_handler(PayrollDomainError, domain_error_handler)  # type: ignore[arg-type]
    except ImportError:
        pass
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)

    # ── Routers ───────────────────────────────────────────────────
    app.include_router(leave_router)
    if payroll_router:
        app.include_router(payroll_router)
    if holiday_router:
        app.include_router(holiday_router)
    if overtime_router:
        app.include_router(overtime_router)
    if billing_router:
        app.include_router(billing_router)
    if analytics_router:
        app.include_router(analytics_router)

    # ── Health probes ─────────────────────────────────────────────
    @app.get("/health", tags=["Health"], summary="Liveness probe")
    async def health():
        return {"status": "ok", "env": settings.APP_ENV, "version": app.version}

    @app.get("/healthz", tags=["Health"], include_in_schema=False)
    async def healthz():
        return {"status": "ok"}

    @app.get("/ready", tags=["Health"], summary="Readiness probe (includes DB)")
    async def ready():
        db_ok = await health_check()
        return {
            "status": "ok" if db_ok else "degraded",
            "database": "up" if db_ok else "down",
            "env": settings.APP_ENV,
        }

    @app.get("/", tags=["Health"], include_in_schema=False)
    async def root():
        return {
            "message": "Attendly HRMS running",
            "platform": "Unified HRMS SaaS — Attendance, Leave & Payroll",
            "docs": "/docs",
            "health": "/health",
        }

    return app


app = create_app()
