"""
Celery tasks for the Leave module.

Scheduled via Celery beat (see app/core/celery_app.py beat_schedule):
    "run-monthly-leave-accrual": {
        "task": "app.modules.leave.tasks.run_accrual_all_companies",
        "schedule": crontab(day_of_month=1, hour=1, minute=0),  # 01:00 on the 1st
    }
    "escalate-overdue-approvals": {
        "task": "app.modules.leave.tasks.escalate_overdue_approvals",
        "schedule": crontab(minute="*/30"),  # every 30 min
    }
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.database import AsyncSessionLocal
from app.core.logging import get_logger
from app.modules.company.repository.company_repository import CompanyRepository
from app.modules.leave.adapters.notification_adapter import DbNotificationAdapter
from app.modules.leave.models.leave import LeaveApplicationStatus, LeaveApprovalStep
from app.modules.leave.ports import DefaultEmployeeDirectoryAdapter
from app.modules.leave.repository.leave_repository import LeaveRepository
from app.modules.leave.service.leave_service import LeaveService

logger = get_logger(__name__)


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
    logger.info("leave_accrual_completed", results=results)
    return results


@celery_app.task(name="app.modules.leave.tasks.escalate_overdue_approvals", bind=True, max_retries=3)
def escalate_overdue_approvals(self):
    """Every 30 min: find pending approval steps past auto_escalate_after_hours and notify/escalate.

    Two modes per LeavePolicyApprover:
    - If next level exists → bump LeaveApplication.current_approval_level and notify next approver.
    - If at last level (no next) → send reminder to current approver (no level bump).
    """
    try:
        asyncio.run(_escalate_overdue_approvals())
    except Exception as exc:  # noqa: BLE001
        raise self.retry(exc=exc, countdown=120)


async def _escalate_overdue_approvals() -> int:
    now = datetime.now(timezone.utc)
    escalated = 0
    async with AsyncSessionLocal() as session:
        # Join pending steps with their policy to get SLA
        # 1) Find pending approval steps where now - created_at > auto_escalate_after_hours
        stmt = (
            select(LeaveApprovalStep)
            .where(LeaveApprovalStep.status == LeaveApplicationStatus.PENDING)
        )
        steps = (await session.execute(stmt)).scalars().all()

        for step in steps:
            # Load parent application
            from app.modules.leave.models.leave import LeaveApplication, LeavePolicyApprover

            app_stmt = select(LeaveApplication).where(LeaveApplication.id == step.leave_application_id)
            app_row = (await session.execute(app_stmt)).scalar_one_or_none()
            if not app_row or app_row.status != LeaveApplicationStatus.PENDING:
                continue
            # Only act on current level
            if step.level != app_row.current_approval_level:
                continue

            # Resolve policy SLA for this company/type/level
            policy_stmt = select(LeavePolicyApprover).where(
                LeavePolicyApprover.company_id == app_row.company_id,
                LeavePolicyApprover.level == step.level,
            ).where(
                (LeavePolicyApprover.leave_type_id == app_row.leave_type_id)
                | (LeavePolicyApprover.leave_type_id.is_(None))
            ).order_by(LeavePolicyApprover.leave_type_id.desc().nulls_last()).limit(1)
            policy = (await session.execute(policy_stmt)).scalar_one_or_none()
            if not policy or not policy.auto_escalate_after_hours:
                continue

            elapsed_h = (now - (step.created_at or now)).total_seconds() / 3600
            if elapsed_h < policy.auto_escalate_after_hours:
                continue

            # Check next level exists
            next_policy = (
                await session.execute(
                    select(LeavePolicyApprover).where(
                        LeavePolicyApprover.company_id == app_row.company_id,
                        LeavePolicyApprover.level == step.level + 1,
                    ).where(
                        (LeavePolicyApprover.leave_type_id == app_row.leave_type_id)
                        | (LeavePolicyApprover.leave_type_id.is_(None))
                    ).limit(1)
                )
            ).scalar_one_or_none()

            notifier = DbNotificationAdapter(session)
            if next_policy:
                # Escalate: skip current, bump level, resolve next approver
                step.status = LeaveApplicationStatus.ESCALATED
                step.comment = f"Auto-escalated after {policy.auto_escalate_after_hours}h SLA breach"
                step.acted_at = now
                app_row.current_approval_level += 1
                # Create next step if missing (idempotent)
                next_step_stmt = select(LeaveApprovalStep).where(
                    LeaveApprovalStep.leave_application_id == app_row.id,
                    LeaveApprovalStep.level == next_policy.level,
                )
                next_step = (await session.execute(next_step_stmt)).scalar_one_or_none()
                next_approver_id = next_step.approver_id if next_step else None
                if next_approver_id:
                    await notifier.notify(
                        next_approver_id,
                        "leave_approval_escalated",
                        {"application_id": str(app_row.id), "from_level": step.level, "to_level": next_policy.level},
                    )
                logger.info("leave_escalated", application_id=str(app_row.id), from_level=step.level, to_level=next_policy.level)
                escalated += 1
            else:
                # Reminder to current approver
                await notifier.notify(
                    step.approver_id,
                    "leave_approval_reminder",
                    {"application_id": str(app_row.id), "level": step.level, "elapsed_hours": round(elapsed_h, 1)},
                )
                logger.info("leave_reminder_sent", application_id=str(app_row.id), approver=str(step.approver_id))
                escalated += 1

        await session.commit()
    if escalated:
        logger.info("escalation_run_complete", count=escalated)
    return escalated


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
