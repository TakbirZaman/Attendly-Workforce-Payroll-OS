from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import and_, delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.leave.models.leave import (
    LeaveApplication,
    LeaveApplicationStatus,
    LeaveApprovalStep,
    LeaveBalance,
    LeavePolicyApprover,
    LeaveType,
)


class LeaveRepository:
    """
    All queries here are tenant-scoped by company_id. company_id is always
    taken from the authenticated user's JWT claims in the service layer,
    NEVER from client-supplied input, to prevent cross-tenant data leaks.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    # ---------- Concurrency helper (added during merge/hardening pass) -----

    async def acquire_employee_leave_lock(self, employee_id: uuid.UUID) -> None:
        """
        Postgres transaction-scoped advisory lock, keyed on the employee id.
        Serializes 'submit a leave application' calls for the same employee
        so two concurrent requests can't both pass the overlap check against
        the same pre-insert snapshot and create two overlapping approved
        applications. Released automatically at COMMIT/ROLLBACK — no
        explicit unlock needed, and it never blocks other employees.

        The original upload had no such guard: list_overlapping_applications
        was a plain SELECT with no lock, so two simultaneous submissions for
        the same date range could both observe "no overlap" and both insert.
        """
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"leave:{employee_id}"},
        )

    # ---------- LeaveType ----------

    async def create_leave_type(self, company_id: uuid.UUID, **fields) -> LeaveType:
        leave_type = LeaveType(company_id=company_id, **fields)
        self.session.add(leave_type)
        await self.session.flush()
        return leave_type

    async def get_leave_type(self, company_id: uuid.UUID, leave_type_id: uuid.UUID) -> LeaveType | None:
        stmt = select(LeaveType).where(
            LeaveType.id == leave_type_id, LeaveType.company_id == company_id
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_leave_type_by_code(self, company_id: uuid.UUID, code: str) -> LeaveType | None:
        stmt = select(LeaveType).where(LeaveType.company_id == company_id, LeaveType.code == code)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_leave_types(self, company_id: uuid.UUID, active_only: bool = True) -> list[LeaveType]:
        stmt = select(LeaveType).where(LeaveType.company_id == company_id)
        if active_only:
            stmt = stmt.where(LeaveType.is_active.is_(True))
        return list((await self.session.execute(stmt)).scalars().all())

    # ---------- LeaveBalance ----------

    async def get_balance(
        self,
        company_id: uuid.UUID,
        employee_id: uuid.UUID,
        leave_type_id: uuid.UUID,
        year: int,
        for_update: bool = False,
    ) -> LeaveBalance | None:
        """
        for_update=True locks the row (SELECT ... FOR UPDATE) for the
        duration of the enclosing transaction. Callers that read-then-write
        the balance (apply_for_leave's check, decide_step's debit, cancel's
        credit-back) must pass for_update=True so two concurrent
        transactions can't both read the same available_days snapshot and
        both proceed — the second transaction blocks until the first
        commits, then sees the updated value. The original upload never
        locked this row, which is a real double-spend risk under load.
        """
        stmt = select(LeaveBalance).where(
            LeaveBalance.company_id == company_id,
            LeaveBalance.employee_id == employee_id,
            LeaveBalance.leave_type_id == leave_type_id,
            LeaveBalance.year == year,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_balances_for_employee(
        self, company_id: uuid.UUID, employee_id: uuid.UUID, year: int
    ) -> list[LeaveBalance]:
        stmt = (
            select(LeaveBalance)
            .options(selectinload(LeaveBalance.leave_type))
            .where(
                LeaveBalance.company_id == company_id,
                LeaveBalance.employee_id == employee_id,
                LeaveBalance.year == year,
            )
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def create_balance(self, **fields) -> LeaveBalance:
        balance = LeaveBalance(**fields)
        self.session.add(balance)
        await self.session.flush()
        return balance

    async def list_all_balances_for_accrual(self, company_id: uuid.UUID, year: int) -> list[LeaveBalance]:
        """Used by the Celery accrual job to fetch every balance row needing a credit run."""
        stmt = select(LeaveBalance).where(
            LeaveBalance.company_id == company_id, LeaveBalance.year == year
        )
        return list((await self.session.execute(stmt)).scalars().all())

    # ---------- LeaveApplication ----------

    async def create_application(self, **fields) -> LeaveApplication:
        # Ensure approval_steps is initialized as loaded empty list to avoid
        # MissingGreenlet async lazy-load on Pydantic serialization (bug #4)
        if "approval_steps" not in fields:
            fields["approval_steps"] = []
        application = LeaveApplication(**fields)
        self.session.add(application)
        await self.session.flush()
        # Mark relationship as loaded
        # SQLAlchemy 2.0: after flush, accessing via object is safe if we set it
        if not hasattr(application, "approval_steps") or application.approval_steps is None:
            application.approval_steps = []
        return application

    async def get_application(
        self, company_id: uuid.UUID, application_id: uuid.UUID, for_update: bool = False
    ) -> LeaveApplication | None:
        stmt = (
            select(LeaveApplication)
            .options(selectinload(LeaveApplication.approval_steps))
            .where(
                LeaveApplication.id == application_id,
                LeaveApplication.company_id == company_id,
            )
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_overlapping_applications(
        self,
        company_id: uuid.UUID,
        employee_id: uuid.UUID,
        start_date: date,
        end_date: date,
        exclude_statuses: tuple[LeaveApplicationStatus, ...] = (
            LeaveApplicationStatus.REJECTED,
            LeaveApplicationStatus.CANCELLED,
        ),
    ) -> list[LeaveApplication]:
        """Detect date-range overlap to prevent duplicate/double leave bookings.
        Call acquire_employee_leave_lock(employee_id) first in the same
        transaction so this check-then-insert sequence is race-free."""
        stmt = select(LeaveApplication).where(
            LeaveApplication.company_id == company_id,
            LeaveApplication.employee_id == employee_id,
            LeaveApplication.status.notin_(exclude_statuses),
            LeaveApplication.start_date <= end_date,
            LeaveApplication.end_date >= start_date,
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_applications(
        self,
        company_id: uuid.UUID,
        employee_id: uuid.UUID | None = None,
        status: LeaveApplicationStatus | None = None,
        leave_type_id: uuid.UUID | None = None,
        start_date_from: date | None = None,
        start_date_to: date | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[LeaveApplication], int]:
        conditions = [LeaveApplication.company_id == company_id]
        if employee_id:
            conditions.append(LeaveApplication.employee_id == employee_id)
        if status:
            conditions.append(LeaveApplication.status == status)
        if leave_type_id:
            conditions.append(LeaveApplication.leave_type_id == leave_type_id)
        if start_date_from:
            conditions.append(LeaveApplication.start_date >= start_date_from)
        if start_date_to:
            conditions.append(LeaveApplication.start_date <= start_date_to)

        count_stmt = select(func.count()).select_from(LeaveApplication).where(and_(*conditions))
        total = (await self.session.execute(count_stmt)).scalar_one()

        stmt = (
            select(LeaveApplication)
            .options(selectinload(LeaveApplication.approval_steps))
            .where(and_(*conditions))
            .order_by(LeaveApplication.applied_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return rows, total

    async def pending_applications_for_approver(
        self, company_id: uuid.UUID, approver_id: uuid.UUID
    ) -> list[LeaveApplication]:
        stmt = (
            select(LeaveApplication)
            .join(LeaveApprovalStep, LeaveApprovalStep.leave_application_id == LeaveApplication.id)
            .options(selectinload(LeaveApplication.approval_steps))
            .where(
                LeaveApplication.company_id == company_id,
                LeaveApplication.status == LeaveApplicationStatus.PENDING,
                LeaveApprovalStep.approver_id == approver_id,
                LeaveApprovalStep.status == LeaveApplicationStatus.PENDING,
                LeaveApprovalStep.level == LeaveApplication.current_approval_level,
            )
        )
        return list((await self.session.execute(stmt)).scalars().all())

    # ---------- Approval chain config ----------

    async def get_approval_chain(
        self, company_id: uuid.UUID, leave_type_id: uuid.UUID
    ) -> list[LeavePolicyApprover]:
        """Type-specific chain if configured, else the company-wide default chain."""
        stmt = (
            select(LeavePolicyApprover)
            .where(
                LeavePolicyApprover.company_id == company_id,
                LeavePolicyApprover.leave_type_id == leave_type_id,
            )
            .order_by(LeavePolicyApprover.level)
        )
        specific = list((await self.session.execute(stmt)).scalars().all())
        if specific:
            return specific

        default_stmt = (
            select(LeavePolicyApprover)
            .where(
                LeavePolicyApprover.company_id == company_id,
                LeavePolicyApprover.leave_type_id.is_(None),
            )
            .order_by(LeavePolicyApprover.level)
        )
        return list((await self.session.execute(default_stmt)).scalars().all())

    async def replace_approval_chain(self, company_id: uuid.UUID, leave_type_id: uuid.UUID | None, steps: list[dict]) -> list[LeavePolicyApprover]:
        """Replace one tenant's default or leave-type-specific approval chain."""
        await self.session.execute(
            delete(LeavePolicyApprover).where(
                LeavePolicyApprover.company_id == company_id,
                LeavePolicyApprover.leave_type_id.is_(None) if leave_type_id is None
                else LeavePolicyApprover.leave_type_id == leave_type_id,
            )
        )
        rows = [
            LeavePolicyApprover(company_id=company_id, leave_type_id=leave_type_id, **step)
            for step in steps
        ]
        self.session.add_all(rows)
        await self.session.flush()
        return rows

    async def create_approval_step(self, **fields) -> LeaveApprovalStep:
        step = LeaveApprovalStep(**fields)
        self.session.add(step)
        await self.session.flush()
        return step
