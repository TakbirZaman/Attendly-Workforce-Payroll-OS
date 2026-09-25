"""Structured logging for Attendly HRMS.

- Development: human-readable console output.
- Production: JSON logs (suitable for CloudWatch / ELK / Grafana Loki).
- Request correlation via `request_id` contextvar.
- Never logs secrets (SECRET_KEY, DATABASE_URL redacted).
"""

from __future__ import annotations

import logging
import sys
import uuid
from contextvars import ContextVar
from typing import Any

try:
    import structlog
    from structlog.contextvars import bind_contextvars, unbind_contextvars, merge_contextvars

    _HAS_STRUCTLOG = True
except ImportError:  # graceful fallback when structlog not installed (tests/CI minimal)
    _HAS_STRUCTLOG = False
    structlog = None  # type: ignore[assignment]

    def bind_contextvars(*a, **kw):  # type: ignore[no-redef]
        return None

    def unbind_contextvars(*a, **kw):  # type: ignore[no-redef]
        return None

    def merge_contextvars(*a, **kw):  # type: ignore[no-redef]
        return {}

from app.core.config import settings

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="")
tenant_id_ctx: ContextVar[str] = ContextVar("tenant_id", default="")
user_id_ctx: ContextVar[str] = ContextVar("user_id", default="")

# Redact sensitive keys if they ever slip into logs
REDACT_KEYS = {"password", "secret", "token", "authorization", "DATABASE_URL", "SECRET_KEY"}


def _redact_processor(_: Any, __: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    for k in list(event_dict.keys()):
        if k.lower() in {rk.lower() for rk in REDACT_KEYS}:
            event_dict[k] = "***REDACTED***"
    return event_dict


def configure_logging() -> None:
    """Call once at startup (app/main.py lifespan). Idempotent."""
    level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    if not _HAS_STRUCTLOG:
        logging.basicConfig(format="%(asctime)s %(levelname)s [%(name)s] %(message)s", stream=sys.stderr, level=level, force=True)
        return

    # Shared processors
    processors: list[Any] = [
        merge_contextvars,
        structlog.contextvars.merge_contextvars,  # type: ignore[attr-defined]
        structlog.stdlib.filter_by_level,  # type: ignore[attr-defined]
        structlog.stdlib.add_logger_name,  # type: ignore[attr-defined]
        structlog.stdlib.add_log_level,  # type: ignore[attr-defined]
        structlog.stdlib.PositionalArgumentsFormatter(),  # type: ignore[attr-defined]
        structlog.processors.TimeStamper(fmt="iso"),  # type: ignore[attr-defined]
        structlog.processors.StackInfoRenderer(),  # type: ignore[attr-defined]
        structlog.processors.format_exc_info,  # type: ignore[attr-defined]
        structlog.processors.UnicodeDecoder(),  # type: ignore[attr-defined]
        _redact_processor,
    ]

    if settings.LOG_JSON:
        processors.append(structlog.processors.JSONRenderer())  # type: ignore[attr-defined]
    else:
        processors.append(structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty()))  # type: ignore[attr-defined]

    structlog.configure(  # type: ignore[attr-defined]
        processors=processors,  # type: ignore[arg-type]
        logger_factory=structlog.stdlib.LoggerFactory(),  # type: ignore[attr-defined]
        wrapper_class=structlog.stdlib.BoundLogger,  # type: ignore[attr-defined]
        cache_logger_on_first_use=True,
    )

    # Configure stdlib logging to route through structlog
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=level,
        force=True,
    )
    # Silence noisy libs
    for noisy in ("uvicorn.access", "uvicorn.error"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class _FallbackLogger:
    """Wraps stdlib logger to accept structlog-style kwargs without crashing."""

    def __init__(self, _logger: logging.Logger):
        self._l = _logger

    def _format(self, msg: str, kwargs: dict) -> str:
        if not kwargs:
            return msg
        extra = " ".join(f"{k}={v!r}" for k, v in kwargs.items() if k not in ("exc_info", "stack_info"))
        return f"{msg} {extra}" if extra else msg

    def debug(self, msg: str, *args, **kwargs):  # type: ignore[no-untyped-def]
        exc = kwargs.pop("exc_info", None)
        self._l.debug(self._format(msg, kwargs), *args, exc_info=exc)

    def info(self, msg: str, *args, **kwargs):  # type: ignore[no-untyped-def]
        exc = kwargs.pop("exc_info", None)
        self._l.info(self._format(msg, kwargs), *args, exc_info=exc)

    def warning(self, msg: str, *args, **kwargs):  # type: ignore[no-untyped-def]
        exc = kwargs.pop("exc_info", None)
        self._l.warning(self._format(msg, kwargs), *args, exc_info=exc)

    def error(self, msg: str, *args, **kwargs):  # type: ignore[no-untyped-def]
        exc = kwargs.pop("exc_info", None)
        self._l.error(self._format(msg, kwargs), *args, exc_info=exc)

    def exception(self, msg: str, *args, **kwargs):  # type: ignore[no-untyped-def]
        self._l.exception(self._format(msg, kwargs), *args)


def get_logger(name: str | None = None):  # type: ignore[no-untyped-def]
    if not _HAS_STRUCTLOG:
        return _FallbackLogger(logging.getLogger(name or "attendly"))
    return structlog.get_logger(name)  # type: ignore[attr-defined]


def generate_request_id() -> str:
    rid = uuid.uuid4().hex[:12]
    request_id_ctx.set(rid)
    try:
        bind_contextvars(request_id=rid)
    except Exception:
        pass
    return rid


def clear_request_context() -> None:
    try:
        unbind_contextvars("request_id", "tenant_id", "user_id")
    except Exception:
        pass
    request_id_ctx.set("")
    tenant_id_ctx.set("")
    user_id_ctx.set("")
