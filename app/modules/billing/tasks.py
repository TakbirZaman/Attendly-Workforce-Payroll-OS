"""Billing maintenance — dunning, grace period, suspension."""

from __future__ import annotations

from app.core.celery_app import celery_app
from app.core.logging import get_logger

logger = get_logger(__name__)

GRACE_PERIOD_DAYS = 7


@celery_app.task(name="app.modules.billing.tasks.run_billing_maintenance")
def run_billing_maintenance():  # type: ignore[no-untyped-def]
    logger.info("billing_maintenance_start")
    # 1. Notify expiring in 3 days
    # 2. Suspend past-due > grace period
    # Real impl: query public.subscriptions
    logger.info("billing_maintenance_done")
    return {"notified": 0, "suspended": 0}
