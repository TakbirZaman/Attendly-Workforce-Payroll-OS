"""Database-backed Leave module notification port."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.modules.employee.models.employee import Employee
from app.modules.notifications.models.notification import Notification


class DatabaseNotificationAdapter:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def notify(self, employee_id, event, payload):
        company_id = (await self.session.execute(select(Employee.company_id).where(
            Employee.id == employee_id,
            Employee.is_active.is_(True),
        ))).scalar_one_or_none()
        if company_id is None:
            return
        self.session.add(Notification(
            company_id=company_id,
            employee_id=employee_id,
            event=event,
            payload=payload or {},
        ))
        await self.session.flush()
