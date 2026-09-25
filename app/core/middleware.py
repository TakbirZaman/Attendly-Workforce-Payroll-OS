"""HTTP middleware — request ID, logging, CORS, rate limiting hooks."""

from __future__ import annotations

import time
import uuid

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.logging import generate_request_id, get_logger, request_id_ctx, clear_request_context, tenant_id_ctx
from app.core.config import settings

logger = get_logger(__name__)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assign X-Request-ID, bind tenant/user contextvars, log request lifecycle."""

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        # Request ID: respect client-provided or generate
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request_id_ctx.set(rid)
        # Bind for structured logs (no-op if structlog not installed)
        try:
            from structlog.contextvars import bind_contextvars

            bind_contextvars(request_id=rid)
        except ImportError:
            pass

        start = time.perf_counter()
        try:
            response: Response = await call_next(request)
        except Exception as exc:
            logger.error("request_failed", path=request.url.path, method=request.method, exc_info=exc)
            raise
        finally:
            duration_ms = (time.perf_counter() - start) * 1000
            # Access log (skip health checks to reduce noise)
            if request.url.path not in ("/health", "/healthz", "/ready"):
                logger.info(
                    "request_completed",
                    method=request.method,
                    path=request.url.path,
                    status_code=getattr(response, "status_code", 500) if "response" in locals() else 500,
                    duration_ms=round(duration_ms, 1),
                )
            clear_request_context()

        # Echo request ID
        response.headers["X-Request-ID"] = rid
        # Security headers
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
        return response
