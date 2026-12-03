"""Attendance and shift APIs."""
from __future__ import annotations
import uuid
from datetime import date, datetime, timedelta, time
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import CurrentUser, get_current_user, require_roles
from app.modules.attendance.models.attendance import AttendanceRecord, Shift
from app.modules.attendance.service.attendance_service import AttendanceService

router = APIRouter(prefix="/api/v1/attendance", tags=["Attendance"])


class ShiftCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    start_time: time
    end_time: time
    grace_minutes: int = Field(default=10, ge=0, le=180)
    overtime_after_minutes: int = Field(default=0, ge=0, le=240)


class ShiftOut(BaseModel):
    id: uuid.UUID
    name: str
    start_time: time
    end_time: time
    grace_minutes: int
    overtime_after_minutes: int
    is_active: bool
    model_config = {"from_attributes": True}


class AttendanceOut(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    attendance_date: date
    check_in_at: datetime | None
    check_out_at: datetime | None
    status: str
    source: str
    late_minutes: int
    overtime_minutes: int
    leave_type_code: str | None
    duration_type: str | None
    model_config = {"from_attributes": True}


@router.post("/shifts", response_model=ShiftOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_roles("company_admin", "hr_manager"))])
async def create_shift(payload: ShiftCreate, user: CurrentUser = Depends(get_current_user),
                       session: AsyncSession = Depends(get_db_session)):
    service = AttendanceService(session)
    try:
        shift = await service.create_shift(user.company_id, **payload.model_dump())
        await session.commit()
        return shift
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/shifts", response_model=list[ShiftOut])
async def list_shifts(user: CurrentUser = Depends(get_current_user),
                      session: AsyncSession = Depends(get_db_session)):
    return await AttendanceService(session).list_shifts(user.company_id)


@router.put("/employees/{employee_id}/shift", dependencies=[Depends(require_roles("company_admin", "hr_manager"))])
async def assign_shift(employee_id: uuid.UUID, shift_id: uuid.UUID,
                       user: CurrentUser = Depends(get_current_user),
                       session: AsyncSession = Depends(get_db_session)):
    try:
        employee = await AttendanceService(session).assign_shift(user.company_id, employee_id, shift_id)
        await session.commit()
        return {"employee_id": str(employee.id), "shift_id": str(employee.shift_id)}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/check-in", response_model=AttendanceOut)
async def check_in(user: CurrentUser = Depends(get_current_user),
                   session: AsyncSession = Depends(get_db_session)):
    try:
        record = await AttendanceService(session).check_in(user.company_id, user.employee_id)
        await session.commit()
        return record
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/check-out", response_model=AttendanceOut)
async def check_out(user: CurrentUser = Depends(get_current_user),
                    session: AsyncSession = Depends(get_db_session)):
    try:
        record = await AttendanceService(session).check_out(user.company_id, user.employee_id)
        await session.commit()
        return record
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/me", response_model=list[AttendanceOut])
async def my_attendance(start_date: date = Query(default_factory=lambda: date.today() - timedelta(days=30)),
                        end_date: date = Query(default_factory=date.today),
                        user: CurrentUser = Depends(get_current_user),
                        session: AsyncSession = Depends(get_db_session)):
    if end_date < start_date or (end_date - start_date).days > 366:
        raise HTTPException(status_code=422, detail="Date range must be ordered and no longer than 366 days.")
    return await AttendanceService(session).list_records(user.company_id, user.employee_id, start_date, end_date)


@router.get("/employees/{employee_id}", response_model=list[AttendanceOut],
            dependencies=[Depends(require_roles("company_admin", "hr_manager"))])
async def employee_attendance(employee_id: uuid.UUID,
                              start_date: date = Query(default_factory=lambda: date.today() - timedelta(days=30)),
                              end_date: date = Query(default_factory=date.today),
                              user: CurrentUser = Depends(get_current_user),
                              session: AsyncSession = Depends(get_db_session)):
    if end_date < start_date or (end_date - start_date).days > 366:
        raise HTTPException(status_code=422, detail="Date range must be ordered and no longer than 366 days.")
    from sqlalchemy import select
    from app.modules.employee.models.employee import Employee
    employee = (await session.execute(select(Employee).where(
        Employee.id == employee_id, Employee.company_id == user.company_id
    ))).scalar_one_or_none()
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return await AttendanceService(session).list_records(user.company_id, employee_id, start_date, end_date)
