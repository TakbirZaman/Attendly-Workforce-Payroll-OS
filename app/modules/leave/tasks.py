"""
Celery tasks for the Leave module.

Scheduled via Celery beat (see app/core/celery_app.py beat_schedule):
    "run-monthly-leave-accrual": {
        "task": "app.modules.leave.tasks.run_accrual_all_companies",
        "schedule": crontab(day_of_month=1, hour=1, minute=0),  # 01:00 on the 1st
    }
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

from app.core.celery_app import celery_app
from app.core.database import AsyncSessionLocal
from app.modules.company.repository.company_repository import CompanyRepository  # provided by Company module
from app.modules.leave.ports import DefaultEmployeeDirectoryAdapter
from app.modules.leave.repository.leave_repository import LeaveRepository
from app.modules.leave.service.leave_service import LeaveService
from app.modules.leave.models.leave import LeaveApplicationStatus
from app.modules.notifications.service.notification_adapter import DatabaseNotificationAdapter


@celery_app.task(name="app.modules.leave.tasks.run_accrual_all_companies", bind=True, max_retries=3)
def run_accrual_all_companies(self):
    """Iterates every active tenant and runs the monthly/yearly accrual pass."""
    try:
        asyncio.run(_run_accrual_all_companies())
    except Exception as exc:  # noqa: BLE001
        raise self.retry(exc=exc, countdown=300)


async def _run_accrual_all_companies() -> dict:
    today = date.today()
    results: dict[str, int] = {}
    async with AsyncSessionLocal() as session:
        company_repo = CompanyRepository(session)
        companies = await company_repo.list_active_companies()
        for company in companies:
            service = LeaveService(repo=LeaveRepository(session), employee_port=DefaultEmployeeDirectoryAdapter(session))
            updated = await service.run_accrual_for_company(
                company_id=company.id, year=today.year, as_of=today
            )
            results[str(company.id)] = updated
        await session.commit()
    return results


@celery_app.task(name="app.modules.leave.tasks.escalate_overdue_approvals", bind=True, max_retries=3)
def escalate_overdue_approvals(self):
    """Advance overdue pending approvals to the next configured approver."""
    try:
        return asyncio.run(_escalate_overdue_approvals())
    except Exception as exc:
        raise self.retry(exc=exc, countdown=120)


async def _escalate_overdue_approvals() -> int:
    now = datetime.now(timezone.utc)
    escalated_count = 0

    async with AsyncSessionLocal() as session:
        companies = await CompanyRepository(session).list_active_companies()
        for company in companies:
            repo = LeaveRepository(session)
            service = LeaveService(repo=repo, employee_port=DefaultEmployeeDirectoryAdapter(session), notification_port=DatabaseNotificationAdapter(session))
            page = 1
            while True:
                applications, total = await repo.list_applications(
                    company_id=company.id,
                    status=LeaveApplicationStatus.PENDING,
                    page=page,
                    page_size=100,
                )
                if not applications:
                    break

                for application in applications:
                    current_step = next(
                        (step for step in application.approval_steps
                         if step.level == application.current_approval_level
                         and step.status == LeaveApplicationStatus.PENDING),
                        None,
                    )
                    if current_step is None or current_step.created_at is None:
                        continue

                    chain = await repo.get_approval_chain(company.id, application.leave_type_id)
                    current_policy = next(
                        (policy for policy in chain if policy.level == application.current_approval_level),
                        None,
                    )
                    if current_policy is None or not current_policy.auto_escalate_after_hours:
                        continue

                    created_at = current_step.created_at
                    if created_at.tzinfo is None:
                        created_at = created_at.replace(tzinfo=timezone.utc)
                    overdue_after = timedelta(hours=current_policy.auto_escalate_after_hours)
                    if now - created_at < overdue_after:
                        continue

                    if await service.escalate_application(company.id, application):
                        escalated_count += 1

                if page * 100 >= total:
                    break
                page += 1

        await session.commit()

    return escalated_count


@celery_app.task(name="app.modules.leave.tasks.seed_defaults_for_company", bind=True, max_retries=3)
def seed_defaults_for_company(self, company_id: str):
    """
    Invoked once by the tenant-provisioning pipeline (01_ARCHITECTURE.md §2,
    step 3 "Seed default data") right after this module's tables exist for
    the new tenant. Added during the merge pass — the original upload had
    no seeding path at all, so a freshly provisioned tenant would have zero
    leave types configured until an admin manually created all five.
    """
    try:
        asyncio.run(_seed_defaults_for_company(company_id))
    except Exception as exc:  # noqa: BLE001
        raise self.retry(exc=exc, countdown=60)


async def _seed_defaults_for_company(company_id: str) -> None:
    import uuid as _uuid

    async with AsyncSessionLocal() as session:
        service = LeaveService(repo=LeaveRepository(session), employee_port=DefaultEmployeeDirectoryAdapter(session))
        await service.seed_default_leave_types(company_id=_uuid.UUID(company_id))
        await session.commit()
