"""Celery application — production-ready, with fallback dummy for dev/test.

In production, broker = Redis, result backend = Redis.
In test (no Redis), tasks still decorate correctly and .delay() is a no-op,
so imports don't break — same pattern as before, but now config-driven.
"""

from __future__ import annotations

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

try:
    from celery import Celery
    from celery.schedules import crontab

    celery_app = Celery(
        "attendly",
        broker=settings.CELERY_BROKER_URL,
        backend=settings.CELERY_RESULT_BACKEND,
    )

    # ── Base config ─────────────────────────────────────────────────
    celery_app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="Asia/Dhaka",
        enable_utc=True,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        task_reject_on_worker_lost=True,
        task_time_limit=300,  # 5 min hard limit
        task_soft_time_limit=240,
        beat_schedule={
            "run-monthly-leave-accrual": {
                "task": "app.modules.leave.tasks.run_accrual_all_companies",
                "schedule": crontab(day_of_month=1, hour=1, minute=0),
            },
            "run-billing-maintenance": {
                "task": "app.modules.billing.tasks.run_billing_maintenance",
                "schedule": crontab(hour=2, minute=0),
            },
        },
    )

    # Auto-discover tasks from modules
    celery_app.autodiscover_tasks(
        [
            "app.modules.leave.tasks",
            "app.modules.payroll.tasks",
            "app.modules.billing.tasks",
        ],
        force=False,
    )

    logger.info("celery_configured", broker=settings.CELERY_BROKER_URL)

except ImportError:  # celery not installed (e.g., minimal test env)

    class _DummyCelery:
        def task(self, *args, **kwargs):
            def decorator(fn):
                fn.retry = lambda *a, **kw: None  # type: ignore[attr-defined]
                fn.delay = lambda *a, **kw: None  # type: ignore[attr-defined]
                fn.apply_async = lambda *a, **kw: None  # type: ignore[attr-defined]
                return fn

            return decorator

        def autodiscover_tasks(self, *a, **kw):  # type: ignore[no-untyped-def]
            pass

        @property
        def conf(self):  # type: ignore[no-untyped-def]
            class _Conf:
                def update(self, *a, **kw):  # type: ignore[no-untyped-def]
                    pass

            return _Conf()

    celery_app = _DummyCelery()  # type: ignore[assignment]
    logger.warning("celery_not_installed_using_dummy")
