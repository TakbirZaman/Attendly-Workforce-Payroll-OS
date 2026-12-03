"""Attendance repository and Leave module's real AttendanceUpdatePort adapter."""
from datetime import date, timedelta
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession
from app.modules.attendance.models.attendance import AttendanceRecord, Shift


class AttendanceRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def mark_leave(self, company_id, employee_id, start_date, end_date, leave_type_code, duration_type):
        current = start_date
        while current <= end_date:
            # Bangladesh weekend convention; holiday exclusions are supplied
            # by the Leave calendar adapter when that module is configured.
            if current.weekday() not in (4, 5):
                result = await self.session.execute(select(AttendanceRecord).where(
                    AttendanceRecord.company_id == company_id,
                    AttendanceRecord.employee_id == employee_id,
                    AttendanceRecord.attendance_date == current,
                ).with_for_update())
                record = result.scalar_one_or_none()
                if record is not None:
                    if record.source == "leave" and record.leave_type_code == leave_type_code and record.duration_type == duration_type and record.status in ("on_leave", "on_leave_half_day", "present_half_day_leave"):
                        current += timedelta(days=1)
                        continue
                    if record.check_in_at is not None:
                        if duration_type != "second_half":
                            raise ValueError(f"Attendance already recorded for {current}; first-half leave cannot be applied after check-in.")
                        record.status = "present_half_day_leave"
                    else:
                        record.status = "on_leave_half_day" if duration_type in ("first_half", "second_half") else "on_leave"
                    record.source = "leave"
                    record.leave_type_code = leave_type_code
                    record.duration_type = duration_type
                else:
                    self.session.add(AttendanceRecord(
                        company_id=company_id,
                        employee_id=employee_id,
                        attendance_date=current,
                        status="on_leave_half_day" if duration_type in ("first_half", "second_half") else "on_leave",
                        source="leave",
                        leave_type_code=leave_type_code,
                        duration_type=duration_type,
                    ))
            current += timedelta(days=1)
        await self.session.flush()

    async def unmark_leave(self, company_id, employee_id, start_date, end_date):
        result = await self.session.execute(select(AttendanceRecord).where(
            AttendanceRecord.company_id == company_id,
            AttendanceRecord.employee_id == employee_id,
            AttendanceRecord.attendance_date >= start_date,
            AttendanceRecord.attendance_date <= end_date,
            AttendanceRecord.source == "leave",
        ).with_for_update())
        records = list(result.scalars().all())
        for record in records:
            if record.check_in_at is not None:
                record.status = "present"
                record.source = "manual"
                record.leave_type_code = None
                record.duration_type = None
            else:
                await self.session.delete(record)
        await self.session.flush()

    async def list_records(self, company_id, employee_id, start_date, end_date):
        result = await self.session.execute(select(AttendanceRecord).where(
            AttendanceRecord.company_id == company_id,
            AttendanceRecord.employee_id == employee_id,
            AttendanceRecord.attendance_date >= start_date,
            AttendanceRecord.attendance_date <= end_date,
        ).order_by(AttendanceRecord.attendance_date.desc()))
        return list(result.scalars().all())


class AttendanceUpdateAdapter:
    """Concrete Leave port; shares the caller's DB transaction/session."""
    def __init__(self, session: AsyncSession):
        self.repository = AttendanceRepository(session)

    async def mark_leave(self, **kwargs):
        await self.repository.mark_leave(**kwargs)

    async def unmark_leave(self, company_id, employee_id, start_date, end_date):
        await self.repository.unmark_leave(company_id, employee_id, start_date, end_date)
