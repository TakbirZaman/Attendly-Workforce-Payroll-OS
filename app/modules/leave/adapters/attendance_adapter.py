"""AttendanceUpdatePort — real DB adapter (idempotent mark/unmark)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.attendance.models.attendance import AttendanceRecord


class DbAttendanceAdapter:
    """Writes `on_leave` stubs into `attendance_records`.

    Idempotent: re-marking same range is a no-op (upserts on (company_id, employee_id, date)).
    This is what payroll and absent/late calculations read — they exclude `on_leave` from absent.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def mark_leave(
        self,
        company_id: uuid.UUID,
        employee_id: uuid.UUID,
        start_date: date,
        end_date: date,
        leave_type_code: str,
        duration_type: str,
    ) -> None:
        current = start_date
        while current <= end_date:
            stmt = select(AttendanceRecord).where(
                AttendanceRecord.company_id == company_id,
                AttendanceRecord.employee_id == employee_id,
                AttendanceRecord.date == current,
            )
            existing = (await self.session.execute(stmt)).scalar_one_or_none()
            if existing:
                existing.status = "on_leave"
                existing.source = "leave_sync"
            else:
                rec = AttendanceRecord(
                    company_id=company_id,
                    employee_id=employee_id,
                    date=current,
                    status="on_leave",
                    source="leave_sync",
                )
                self.session.add(rec)
            current += timedelta(days=1)
        await self.session.flush()

    async def unmark_leave(
        self, company_id: uuid.UUID, employee_id: uuid.UUID, start_date: date, end_date: date
    ) -> None:
        current = start_date
        while current <= end_date:
            stmt = select(AttendanceRecord).where(
                AttendanceRecord.company_id == company_id,
                AttendanceRecord.employee_id == employee_id,
                AttendanceRecord.date == current,
                AttendanceRecord.source == "leave_sync",
                AttendanceRecord.status == "on_leave",
            )
            existing = (await self.session.execute(stmt)).scalar_one_or_none()
            if existing:
                # Revert to absent — Attendance nightly job will re-resolve if needed
                existing.status = "absent"
            current += timedelta(days=1)
        await self.session.flush()
