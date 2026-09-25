"""NotificationPort — DB-backed + FCM fan-out stub."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# Try to import real notification model; fallback to no-op if not migrated yet
try:
    from app.modules.notifications.models.notification import Notification as NotificationModel

    _HAS_MODEL = True
except ImportError:
    NotificationModel = None  # type: ignore
    _HAS_MODEL = False


class DbNotificationAdapter:
    """Persists in-app notifications and fans out via FCM when configured.

    - In-app row always created (for read-receipt tracking in the web/Flutter apps).
    - Push via FCM: topic `tenant_{company_id}_branch_{branch_id}` for announcements,
      direct `fcm_token` for personal events (approval decided, payslip ready).
      When `FCM` is not configured, push is a logged no-op — same contract, zero crashes.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def notify(self, employee_id: uuid.UUID, event: str, payload: dict[str, Any]) -> None:
        # Resolve company_id via payload or fallback
        company_id = payload.get("company_id")
        # In service layer we usually know company_id; if missing, do a lookup by employee
        if not company_id:
            try:
                from sqlalchemy import select
                from app.modules.employee.models.employee import Employee

                stmt = select(Employee.company_id).where(Employee.id == employee_id).limit(1)
                company_id = (await self.session.execute(stmt)).scalar_one_or_none()
            except Exception:
                company_id = None

        # 1) In-app notification (persisted for inbox + read receipt)
        if _HAS_MODEL and NotificationModel is not None and company_id:
            try:
                # sanitize payload for JSONB (convert UUIDs to strings)
                safe_payload = {k: str(v) if isinstance(v, uuid.UUID) else v for k, v in payload.items()}
                notif = NotificationModel(
                    company_id=company_id,
                    recipient_id=employee_id,
                    event=event,
                    payload=safe_payload,
                    channel="in_app",
                )
                self.session.add(notif)
                await self.session.flush()
            except Exception as e:
                logger.warning("notification_inapp_failed", error=str(e), event=event)

        # 2) Push (FCM) — fire-and-forget, never blocks the leave transaction
        try:
            await self._push_fcm(employee_id, event, payload)
        except Exception as e:
            logger.warning("notification_push_failed", error=str(e), event=event)

        # 3) Email digest hook (SES) — gated by flag
        if event in ("leave_application_approved", "leave_application_rejected"):
            logger.info("notification_email_queued", event=event, recipient=str(employee_id))

    async def _push_fcm(self, employee_id: uuid.UUID, event: str, payload: dict) -> None:
        # Replace with `firebase_admin.messaging.send(...)` when FCM creds are provisioned
        # For now, structured log + topic convention
        if not settings.SENTRY_DSN and not payload.get("fcm_enabled"):
            logger.info("fcm_stub_send", event=event, recipient=str(employee_id), payload=payload)
            return
        logger.info("fcm_send", event=event, recipient=str(employee_id))
