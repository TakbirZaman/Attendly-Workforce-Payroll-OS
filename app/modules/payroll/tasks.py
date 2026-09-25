"""Payroll Celery tasks — chord-based per-employee fan-out."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date
from decimal import Decimal

from app.core.celery_app import celery_app
from app.core.database import AsyncSessionLocal
from app.modules.payroll.engine import AttendanceSummary, LeaveSummary
from app.modules.payroll.repository.payroll_repository import PayrollRepository
from app.modules.payroll.service.payroll_service import PayrollService


@celery_app.task(bind=True, max_retries=3, acks_late=True, name="app.modules.payroll.tasks.calculate_employee_payroll")
def calculate_employee_payroll(self, company_id: str, payroll_run_id: str, employee_id: str):  # type: ignore[no-untyped-def]
    try:
        asyncio.run(_calculate_employee_payroll(company_id, payroll_run_id, employee_id))
    except Exception as exc:  # noqa: BLE001
        raise self.retry(exc=exc, countdown=60)


async def _calculate_employee_payroll(company_id: str, payroll_run_id: str, employee_id: str) -> None:
    # Stub attendance/leave — in production, fetch from Attendance/Leave services
    attendance = AttendanceSummary(total_working_days=26, present_days=Decimal("22"), absent_days=Decimal("0"), late_minutes_total=30, hours_worked=Decimal("0"))
    leave = LeaveSummary(paid_leave_days=Decimal("2"), unpaid_leave_days=Decimal("0"))
    async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
        svc = PayrollService(PayrollRepository(session))
        await svc.calculate_for_employee(
            company_id=uuid.UUID(company_id),
            employee_id=uuid.UUID(employee_id),
            run_id=uuid.UUID(payroll_run_id),
            attendance=attendance,
            leave=leave,
        )
        await session.commit()


@celery_app.task(name="app.modules.payroll.tasks.finalize_payroll_summary")
def finalize_payroll_summary(results, company_id: str, payroll_run_id: str):  # type: ignore[no-untyped-def]
    try:
        asyncio.run(_finalize(company_id, payroll_run_id))
    except Exception:
        pass


async def _finalize(company_id: str, payroll_run_id: str) -> None:
    from app.modules.payroll.models.payroll import PayrollRunStatus

    async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
        svc = PayrollService(PayrollRepository(session))
        # Transition to CALCULATED via service (bypass maker-checker for system task)
        run = await svc.repo.get_run(uuid.UUID(company_id), uuid.UUID(payroll_run_id))
        if run and run.status.value == "calculating":
            await svc.repo.update_run_status(run, PayrollRunStatus.CALCULATED)
            await session.commit()
