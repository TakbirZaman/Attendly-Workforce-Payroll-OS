from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field

from app.core.database import get_db_session
from app.modules.attendance.repository.attendance_repository import AttendanceUpdateAdapter
from app.modules.payroll.service.payroll_service import PayrollLeaveAdapter
from app.modules.notifications.service.notification_adapter import DatabaseNotificationAdapter
from app.core.security import CurrentUser, get_current_user, require_roles
from app.modules.leave.exceptions import LeaveDomainError
from app.modules.leave.models.leave import LeaveApplicationStatus
from app.modules.leave.ports import DefaultEmployeeDirectoryAdapter
from app.modules.leave.repository.leave_repository import LeaveRepository
from app.modules.leave.schemas.leave import (
    LeaveApplicationCreate,
    LeaveApplicationOut,
    LeaveApprovalDecision,
    LeaveBalanceOut,
    LeaveTypeCreate,
    LeaveTypeOut,
)
from app.modules.leave.service.leave_service import LeaveService

router = APIRouter(prefix="/api/v1/leave", tags=["Leave Management"])


def get_leave_service(session: AsyncSession = Depends(get_db_session)) -> LeaveService:
    """
    DI composition point. Fixed during merge: the original upload never
    passed an employee_port, so every apply_for_leave() call would hit the
    NotImplementedError in _resolve_approver. Real Attendance/Payroll/
    Notification adapters should replace the Null* defaults here once those
    modules exist — see ports.py for the interfaces to implement against.
    """
    repo = LeaveRepository(session)
    return LeaveService(
        repo=repo,
        employee_port=DefaultEmployeeDirectoryAdapter(session),
        attendance_port=AttendanceUpdateAdapter(session),
        payroll_port=PayrollLeaveAdapter(session),
        notification_port=DatabaseNotificationAdapter(session),
    )


def _handle_domain_error(exc: LeaveDomainError):
    raise HTTPException(status_code=exc.status_code, detail=exc.message)




class ApprovalStepConfig(BaseModel):
    level: int = Field(ge=1, le=5)
    approver_role: Literal["reporting_manager", "hr_manager", "company_admin"]
    auto_escalate_after_hours: int | None = Field(default=None, ge=1, le=720)


class ApprovalChainReplace(BaseModel):
    leave_type_id: uuid.UUID | None = None
    steps: list[ApprovalStepConfig] = Field(min_length=1, max_length=5)


# ---------- Leave Types (Admin/HR configuration) ----------



@router.put(
    "/approval-chain",
    dependencies=[Depends(require_roles("company_admin", "hr_manager"))],
)
async def replace_approval_chain(
    payload: ApprovalChainReplace,
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    try:
        steps = await service.replace_approval_chain(
            user.company_id,
            payload.leave_type_id,
            [step.model_dump() for step in payload.steps],
        )
        await service.repo.session.commit()
        return {
            "leave_type_id": str(payload.leave_type_id) if payload.leave_type_id else None,
            "steps": [
                {
                    "level": step.level,
                    "approver_role": step.approver_role,
                    "auto_escalate_after_hours": step.auto_escalate_after_hours,
                }
                for step in steps
            ],
        }
    except LeaveDomainError as exc:
        await service.repo.session.rollback()
        _handle_domain_error(exc)
    except ValueError as exc:
        await service.repo.session.rollback()
        raise HTTPException(status_code=422, detail=str(exc))

@router.post(
    "/types",
    response_model=LeaveTypeOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles("company_admin", "hr_manager"))],
)
async def create_leave_type(
    payload: LeaveTypeCreate,
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    leave_type = await service.repo.create_leave_type(company_id=user.company_id, **payload.model_dump())
    await service.repo.session.commit()
    return leave_type


@router.get("/types", response_model=list[LeaveTypeOut])
async def list_leave_types(
    active_only: bool = Query(True),
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    return await service.repo.list_leave_types(company_id=user.company_id, active_only=active_only)


@router.post(
    "/types/seed-defaults",
    response_model=list[LeaveTypeOut],
    dependencies=[Depends(require_roles("company_admin"))],
)
async def seed_default_leave_types(
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    """
    Manual trigger for the same seed the tenant-provisioning pipeline runs
    automatically on signup — exposed here so an existing tenant can also
    pull in the 5 standard leave types (Casual/Sick/Annual/Unpaid/
    Maternity) if they skipped that step or want to restore a deleted
    default. Safe to call repeatedly (existing codes are left untouched).
    """
    types = await service.seed_default_leave_types(company_id=user.company_id)
    await service.repo.session.commit()
    return types


# ---------- Leave Balances ----------

@router.get("/balances/me", response_model=list[LeaveBalanceOut])
async def get_my_balances(
    year: int = Query(default_factory=lambda: date.today().year),
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    balances = await service.repo.list_balances_for_employee(user.company_id, user.employee_id, year)
    return [
        LeaveBalanceOut(
            leave_type_id=b.leave_type_id,
            leave_type_code=b.leave_type.code,
            year=b.year,
            opening_balance=b.opening_balance,
            accrued_days=b.accrued_days,
            used_days=b.used_days,
            carried_forward_days=b.carried_forward_days,
            encashed_days=b.encashed_days,
            available_days=b.available_days,
        )
        for b in balances
    ]


# ---------- Leave Applications ----------

@router.post("/applications", response_model=LeaveApplicationOut, status_code=status.HTTP_201_CREATED)
async def apply_for_leave(
    payload: LeaveApplicationCreate,
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    try:
        application = await service.apply_for_leave(
            company_id=user.company_id,
            employee_id=user.employee_id,
            employee_branch_id=user.branch_id,
            employee_gender=user.gender,
            leave_type_id=payload.leave_type_id,
            start_date=payload.start_date,
            end_date=payload.end_date,
            duration_type=payload.duration_type,
            reason=payload.reason,
            document_url=payload.document_url,
        )
        await service.repo.session.commit()
        return application
    except LeaveDomainError as exc:
        await service.repo.session.rollback()
        _handle_domain_error(exc)


@router.get("/applications/me", response_model=list[LeaveApplicationOut])
async def my_applications(
    status_filter: str | None = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    # Fixed during merge: the original upload passed the raw query string
    # straight to the repository's `status` filter, which is typed as
    # LeaveApplicationStatus | None. An invalid value (typo, wrong case)
    # would silently fail to filter instead of returning a clear 422.
    parsed_status: LeaveApplicationStatus | None = None
    if status_filter is not None:
        try:
            parsed_status = LeaveApplicationStatus(status_filter)
        except ValueError:
            valid = ", ".join(s.value for s in LeaveApplicationStatus)
            raise HTTPException(422, f"Invalid status '{status_filter}'. Must be one of: {valid}")

    rows, _total = await service.repo.list_applications(
        company_id=user.company_id,
        employee_id=user.employee_id,
        status=parsed_status,
        page=page,
        page_size=page_size,
    )
    return rows


@router.get(
    "/applications/pending-approvals",
    response_model=list[LeaveApplicationOut],
    dependencies=[Depends(require_roles("company_admin", "hr_manager"))],
)
async def pending_approvals(
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    return await service.repo.pending_applications_for_approver(user.company_id, user.employee_id)


@router.post("/applications/{application_id}/decision", response_model=LeaveApplicationOut)
async def decide_application(
    application_id: uuid.UUID,
    payload: LeaveApprovalDecision,
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    try:
        application = await service.decide_step(
            company_id=user.company_id,
            application_id=application_id,
            approver_id=user.employee_id,
            approve=payload.approve,
            comment=payload.comment,
        )
        await service.repo.session.commit()
        return application
    except LeaveDomainError as exc:
        await service.repo.session.rollback()
        _handle_domain_error(exc)
    except ValueError as exc:
        await service.repo.session.rollback()
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/applications/{application_id}/cancel", response_model=LeaveApplicationOut)
async def cancel_application(
    application_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    service: LeaveService = Depends(get_leave_service),
):
    try:
        application = await service.cancel_application(
            company_id=user.company_id,
            application_id=application_id,
            employee_id=user.employee_id,
        )
        await service.repo.session.commit()
        return application
    except LeaveDomainError as exc:
        await service.repo.session.rollback()
        _handle_domain_error(exc)
    except ValueError as exc:
        await service.repo.session.rollback()
        raise HTTPException(status_code=409, detail=str(exc))
