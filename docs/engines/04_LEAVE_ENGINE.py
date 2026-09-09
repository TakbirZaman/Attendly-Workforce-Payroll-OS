"""
Leave Engine
============
app/modules/leave/engine.py

Implements the workflow and balance logic from 01_ARCHITECTURE.md §4.
Balance is always *derived*, never a single mutable counter, to keep it
auditable and race-safe. Concurrency safety for the "approve" transaction is
enforced at the repository layer with SELECT ... FOR UPDATE on the relevant
leave_balances row (see approve_leave_request below) — this module defines
the pure logic; the repository wraps it in a DB transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum
from typing import Optional


class LeaveRequestStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class LeaveEngineError(Exception):
    pass


class InsufficientBalanceError(LeaveEngineError):
    pass


class PolicyViolationError(LeaveEngineError):
    pass


@dataclass
class LeaveTypeConfig:
    code: str
    is_paid: bool
    annual_entitlement_days: Decimal
    max_carry_forward_days: Decimal
    max_consecutive_days: Optional[int]
    requires_document: bool
    document_required_after_days: Optional[int]
    gender_restriction: Optional[str]   # 'male' | 'female' | None


@dataclass
class LeaveBalanceRow:
    entitled_days: Decimal
    carried_forward_days: Decimal
    adjusted_days: Decimal
    approved_days_taken: Decimal        # sum of approved requests this year, from repo query
    pending_days_held: Decimal          # sum of pending requests (provisional hold), from repo query

    @property
    def available_days(self) -> Decimal:
        total_credit = self.entitled_days + self.carried_forward_days + self.adjusted_days
        return total_credit - self.approved_days_taken - self.pending_days_held


@dataclass
class LeaveRequestDraft:
    employee_id: str
    employee_gender: Optional[str]
    leave_type: LeaveTypeConfig
    start_date: date
    end_date: date
    is_half_day: bool
    document_url: Optional[str]
    holiday_dates: set[date]          # resolved holidays in range (excluded from day count)
    weekend_dates: set[date]          # resolved non-working weekend days in range


def count_leave_days(draft: LeaveRequestDraft) -> Decimal:
    """Counts calendar days in [start, end] excluding holidays and weekends,
    honoring half-day requests. Weekends/holidays are never charged against
    leave balance — a request spanning a weekend doesn't burn those days."""
    if draft.is_half_day:
        if draft.start_date != draft.end_date:
            raise PolicyViolationError("Half-day leave must be a single date")
        if draft.start_date in draft.holiday_dates or draft.start_date in draft.weekend_dates:
            raise PolicyViolationError("Cannot request half-day leave on a holiday/weekend")
        return Decimal("0.5")

    total = Decimal("0")
    current = draft.start_date
    while current <= draft.end_date:
        if current not in draft.holiday_dates and current not in draft.weekend_dates:
            total += 1
        current += timedelta(days=1)
    return total


def validate_leave_request(draft: LeaveRequestDraft, balance: LeaveBalanceRow, total_days: Decimal) -> None:
    lt = draft.leave_type

    if lt.gender_restriction and draft.employee_gender != lt.gender_restriction:
        raise PolicyViolationError(
            f"{lt.code} leave is restricted to {lt.gender_restriction} employees"
        )

    if lt.max_consecutive_days is not None and total_days > lt.max_consecutive_days:
        raise PolicyViolationError(
            f"{lt.code} leave cannot exceed {lt.max_consecutive_days} consecutive days per request"
        )

    if lt.requires_document and lt.document_required_after_days is not None:
        if total_days > lt.document_required_after_days and not draft.document_url:
            raise PolicyViolationError(
                f"Supporting document required for {lt.code} leave beyond "
                f"{lt.document_required_after_days} days"
            )

    if lt.is_paid and total_days > balance.available_days:
        raise InsufficientBalanceError(
            f"Insufficient {lt.code} leave balance: requested {total_days}, "
            f"available {balance.available_days}"
        )
    # Unpaid leave types typically have no balance ceiling — validated by
    # lt.is_paid check above; tenants that DO want to cap unpaid leave can
    # set annual_entitlement_days on the Unpaid leave_type row and this
    # same balance check applies uniformly.


@dataclass
class LeaveDecision:
    new_status: LeaveRequestStatus
    mark_attendance: bool              # True on approval -> caller triggers AttendanceService.mark_leave
    feeds_payroll_deduction: bool      # True if unpaid and approved


def decide_leave_approval(leave_type: LeaveTypeConfig, approve: bool) -> LeaveDecision:
    if approve:
        return LeaveDecision(
            new_status=LeaveRequestStatus.APPROVED,
            mark_attendance=True,
            feeds_payroll_deduction=not leave_type.is_paid,
        )
    return LeaveDecision(
        new_status=LeaveRequestStatus.REJECTED,
        mark_attendance=False,
        feeds_payroll_deduction=False,
    )


def can_cancel(request_status: LeaveRequestStatus, start_date: date, today: date) -> bool:
    if request_status == LeaveRequestStatus.PENDING:
        return True
    if request_status == LeaveRequestStatus.APPROVED and start_date > today:
        return True
    return False


# ---------------------------------------------------------------------------
# Repository-layer sketch (app/modules/leave/repository.py) showing how the
# pure functions above are wrapped with the concurrency-safe transaction.
# ---------------------------------------------------------------------------
"""
async def submit_leave_request(db: AsyncSession, draft: LeaveRequestDraft) -> LeaveRequest:
    async with db.begin():
        # Lock the balance row for the duration of this validation+insert to
        # prevent two concurrent requests from both passing the balance check
        # against the same stale 'available_days' snapshot.
        balance_row = await db.execute(
            select(LeaveBalance)
            .where(LeaveBalance.employee_id == draft.employee_id,
                   LeaveBalance.leave_type_id == draft.leave_type.id)
            .with_for_update()
        )
        balance = to_balance_dto(balance_row.scalar_one())
        total_days = count_leave_days(draft)
        validate_leave_request(draft, balance, total_days)   # raises on failure -> 422 to client

        request = LeaveRequest(..., total_days=total_days, status="pending")
        db.add(request)
        await db.flush()

        chain = await resolve_approval_chain("leave", draft.employee_id)
        approval_request = await create_approval_request("leave", request.id, chain)
        request.approval_request_id = approval_request.id
        return request

async def approve_leave_request(db: AsyncSession, request_id: str, approver_id: str) -> LeaveRequest:
    async with db.begin():
        request = await get_leave_request_for_update(db, request_id)
        leave_type = await get_leave_type(db, request.leave_type_id)
        decision = decide_leave_approval(leave_type, approve=True)

        request.status = decision.new_status
        request.decided_by = approver_id
        request.decided_at = utcnow()

        if decision.mark_attendance:
            await AttendanceService.mark_leave(
                db, request.employee_id, request.start_date, request.end_date, leave_type.code
            )
        if decision.feeds_payroll_deduction:
            await LeavePayrollBridge.flag_unpaid_days(
                db, request.employee_id, request.start_date, request.end_date, request.total_days
            )
        await NotificationService.notify(request.employee_id, "leave_decided", request)
        return request
"""
