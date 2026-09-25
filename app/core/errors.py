"""Unified error envelope and handlers.

Spec §5: all errors return {"error": {"code": "...", "message": "...", "details": {}}}
with a machine-readable `code` so clients can branch without string-matching.

Industry additions:
- Request-ID echo for traceability.
- Structured logging of 5xx.
- Validation errors normalized to same envelope.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger, request_id_ctx

logger = get_logger(__name__)


def error_envelope(
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    status_code: int = 400,
    request: Request | None = None,
) -> JSONResponse:
    payload: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
        }
    }
    # Echo request ID for support correlation
    rid = ""
    try:
        rid = request_id_ctx.get("") if request is None else request.headers.get("X-Request-ID", request_id_ctx.get(""))
    except Exception:
        rid = ""
    headers = {}
    if rid:
        headers["X-Request-ID"] = rid
    return JSONResponse(status_code=status_code, content=jsonable_encoder(payload), headers=headers)


async def domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handles LeaveDomainError and any future *DomainError subclasses."""
    code = getattr(exc, "code", exc.__class__.__name__.upper())
    status_code = getattr(exc, "status_code", 400)
    message = getattr(exc, "message", str(exc))
    # Map to spec codes where possible
    return error_envelope(code=code, message=message, status_code=status_code, request=request)


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    # Normalize FastAPI HTTPExceptions to envelope
    code_map = {
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFLICT",
        422: "VALIDATION_ERROR",
        429: "RATE_LIMITED",
    }
    code = code_map.get(exc.status_code, f"HTTP_{exc.status_code}")
    # Preserve detail if it's already an envelope
    if isinstance(exc.detail, dict) and "error" in exc.detail:
        return JSONResponse(status_code=exc.status_code, content=jsonable_encoder(exc.detail))
    return error_envelope(code=code, message=str(exc.detail), status_code=exc.status_code, request=request)


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Collect field errors into details for client-side mapping
    details: dict[str, Any] = {"errors": []}
    try:
        for err in exc.errors():
            details["errors"].append(
                {
                    "loc": err.get("loc", []),
                    "msg": err.get("msg", ""),
                    "type": err.get("type", ""),
                }
            )
    except Exception:
        pass
    return error_envelope(
        code="VALIDATION_ERROR",
        message="Request validation failed",
        details=details,
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        request=request,
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    try:
        logger.error("unhandled_exception", exc_info=exc, path=str(request.url.path))
    except Exception:
        import logging as _lg

        _lg.getLogger("attendly").exception("unhandled_exception at %s", request.url.path, exc_info=exc)
    return error_envelope(
        code="INTERNAL_ERROR",
        message="An unexpected error occurred. Please retry or contact support.",
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        request=request,
    )
