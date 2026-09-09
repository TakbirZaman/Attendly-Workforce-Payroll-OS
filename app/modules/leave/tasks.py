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
from datetime import date

from app.core.celery_app import celery_app
from app.core.database import AsyncSessionLocal
from app.modules.company.repository.company_repository import CompanyRepository  # provided by Company module
from app.modules.leave.ports import DefaultEmployeeDirectoryAdapter
from app.modules.leave.repository.leave_repository import LeaveRepository
from app.modules.leave.service.leave_service import LeaveService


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
    """
    Runs frequently (e.g. every 30 min). Checks LeavePolicyApprover.auto_escalate_after_hours
    against each pending approval step's created_at, and bumps current_approval_level
    or notifies the next approver when the SLA is breached.

    STILL A STUB after the merge pass (returns 0, does nothing) — same as
    the original upload. Left unimplemented deliberately rather than faked:
    it depends on the Announcement/Notification module's outbound-send
    capability, which is a separate module in this project's build plan.
    Wiring it in is mechanical once that module exists: query pending
    LeaveApprovalStep rows whose created_at is older than
    auto_escalate_after_hours, and either bump
    LeaveApplication.current_approval_level to the next configured level or
    call NotificationPort.notify(...) as a reminder, per the chain's policy.
    """
    try:
        asyncio.run(_escalate_overdue_approvals())
    except Exception as exc:  # noqa: BLE001
        raise self.retry(exc=exc, countdown=120)


async def _escalate_overdue_approvals() -> int:
    return 0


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
