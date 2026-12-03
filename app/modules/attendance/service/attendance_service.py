"""Employee check-in/out and shift assignment workflows."""
import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.modules.attendance.models.attendance import AttendanceRecord, Shift
from app.modules.employee.models.employee import Employee
from app.modules.payroll.service.payroll_service import invalidate_calculated_runs


def local_now() -> datetime:
    return datetime.now(ZoneInfo(os.getenv("APP_TIMEZONE", "Asia/Dhaka")))


class AttendanceService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_shift(self, company_id, name, start_time, end_time, grace_minutes, overtime_after_minutes):
        if end_time <= start_time:
            raise ValueError("Shift end time must be after shift start time.")
        if not 0 <= grace_minutes <= 180 or not 0 <= overtime_after_minutes <= 240:
            raise ValueError("Shift grace and overtime thresholds are outside allowed ranges.")
        shift = Shift(company_id=company_id, name=name.strip(), start_time=start_time,
                      end_time=end_time, grace_minutes=grace_minutes,
                      overtime_after_minutes=overtime_after_minutes)
        self.session.add(shift)
        await self.session.flush()
        return shift

    async def list_shifts(self, company_id):
        result = await self.session.execute(select(Shift).where(
            Shift.company_id == company_id, Shift.is_active.is_(True)
        ).order_by(Shift.start_time))
        return list(result.scalars().all())

    async def assign_shift(self, company_id, employee_id, shift_id):
        employee = (await self.session.execute(select(Employee).where(
            Employee.id == employee_id, Employee.company_id == company_id, Employee.is_active.is_(True)
        ))).scalar_one_or_none()
        shift = (await self.session.execute(select(Shift).where(
            Shift.id == shift_id, Shift.company_id == company_id, Shift.is_active.is_(True)
        ))).scalar_one_or_none()
        if employee is None or shift is None:
            raise LookupError("Employee or shift not found.")
        employee.shift_id = shift.id
        await self.session.flush()
        return employee

    async def check_in(self, company_id, employee_id):
        now = local_now()
        today = now.date()
        result = await self.session.execute(select(AttendanceRecord).where(
            AttendanceRecord.company_id == company_id,
            AttendanceRecord.employee_id == employee_id,
            AttendanceRecord.attendance_date == today,
        ).with_for_update())
        record = result.scalar_one_or_none()
        if record and record.status == "on_leave":
            raise ValueError("You are marked on leave today.")
        if record and record.check_in_at:
            raise ValueError("You have already checked in today.")

        employee = (await self.session.execute(select(Employee).where(
            Employee.id == employee_id, Employee.company_id == company_id, Employee.is_active.is_(True)
        ))).scalar_one_or_none()
        if employee is None:
            raise LookupError("Employee not found.")

        shift = None
        if employee.shift_id:
            shift = (await self.session.execute(select(Shift).where(
                Shift.id == employee.shift_id, Shift.company_id == company_id, Shift.is_active.is_(True)
            ))).scalar_one_or_none()

        late_minutes = 0
        if shift:
            shift_start = datetime.combine(today, shift.start_time, tzinfo=now.tzinfo)
            late_minutes = max(0, int((now - shift_start).total_seconds() // 60) - shift.grace_minutes)

        if record is None:
            record = AttendanceRecord(
                company_id=company_id, employee_id=employee_id,
                attendance_date=today, shift_id=shift.id if shift else None,
                status="present", source="manual",
            )
            self.session.add(record)
        record.check_in_at = now
        if record.status == 'on_leave_half_day':
            record.status = 'present_half_day_leave'
        record.late_minutes = late_minutes
        await self.session.flush()
        await invalidate_calculated_runs(self.session, company_id, employee_id, today, today)
        return record

    async def check_out(self, company_id, employee_id):
        now = local_now()
        result = await self.session.execute(select(AttendanceRecord).where(
            AttendanceRecord.company_id == company_id,
            AttendanceRecord.employee_id == employee_id,
            AttendanceRecord.attendance_date == now.date(),
        ).with_for_update())
        record = result.scalar_one_or_none()
        if record is None or record.check_in_at is None:
            raise LookupError("Check-in record not found for today.")
        if record.status == "on_leave":
            raise ValueError("You are marked on leave today.")
        if record.check_out_at is not None:
            raise ValueError("You have already checked out today.")

        record.check_out_at = now
        if record.shift_id:
            shift = (await self.session.execute(select(Shift).where(
                Shift.id == record.shift_id, Shift.company_id == company_id
            ))).scalar_one_or_none()
            if shift:
                shift_end = datetime.combine(now.date(), shift.end_time, tzinfo=now.tzinfo)
                overtime = int((now - shift_end).total_seconds() // 60) - shift.overtime_after_minutes
                record.overtime_minutes = max(0, overtime)
        await self.session.flush()
        await invalidate_calculated_runs(self.session, company_id, employee_id, now.date(), now.date())
        return record

    async def list_records(self, company_id, employee_id, start_date, end_date):
        result = await self.session.execute(select(AttendanceRecord).where(
            AttendanceRecord.company_id == company_id,
            AttendanceRecord.employee_id == employee_id,
            AttendanceRecord.attendance_date >= start_date,
            AttendanceRecord.attendance_date <= end_date,
        ).order_by(AttendanceRecord.attendance_date.desc()))
        return list(result.scalars().all())
