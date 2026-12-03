"""Configured Celery worker and periodic schedule for Attendly."""
import os
from dotenv import load_dotenv

load_dotenv()
from celery import Celery
from celery.schedules import crontab

broker_url = os.getenv("CELERY_BROKER_URL") or os.getenv("REDIS_URL", "redis://localhost:6379/0")
result_backend = os.getenv("CELERY_RESULT_BACKEND") or broker_url

celery_app = Celery(
    "attendly",
    broker=broker_url,
    backend=result_backend,
    include=["app.modules.leave.tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone=os.getenv("APP_TIMEZONE", "Asia/Dhaka"),
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "attendly-monthly-leave-accrual": {
            "task": "app.modules.leave.tasks.run_accrual_all_companies",
            "schedule": crontab(day_of_month=1, hour=1, minute=0),
        },
        "attendly-overdue-approval-escalation": {
            "task": "app.modules.leave.tasks.escalate_overdue_approvals",
            "schedule": crontab(minute="*/30"),
        },
    },
)
