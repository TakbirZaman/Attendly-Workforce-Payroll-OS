"""
Outbound ports for the Leave module.

Following DDD/hexagonal architecture: the Leave domain depends on abstract
interfaces for data/behavior owned by other modules, never on their concrete
models. This keeps modules independently deployable/testable and avoids
circular imports. Concrete adapters are bound at the composition root
(app/core/di.py).

Merge/hardening pass changes (see MERGE_NOTES.md):
- The original upload only defined HolidayCalendarPort. Three ports the
  architecture required were missing entirely, which meant the workflow
  described in the spec (Employee -> Leave Request -> HR Approval ->
  Attendance Update) stopped at "HR Approval" in code — nothing updated
  Attendance, nothing told Payroll about unpaid days, nobody got notified.
  Added: EmployeeDirectoryPort, AttendanceUpdatePort, PayrollLeavePort,
  NotificationPort — each with a Null/default adapter so the module still
  boots standalone before the other modules are wired in, exactly like the
  existing HolidayCalendarPort pattern.
- EmployeeDirectoryPort additionally ships a *real* default adapter
  (DefaultEmployeeDirectoryAdapter) rather than only a stub, because
  `_resolve_approver` in the original leave_service.py raised
  NotImplementedError unconditionally — meaning no leave application could
  ever be submitted successfully out of the box. See MERGE_NOTES.md for the
  assumed Employee table shape and how to adjust it to the real schema.
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Protocol


# ---------------------------------------------------------------------------
# Holiday Calendar (unchanged from original upload)
# ---------------------------------------------------------------------------

class HolidayCalendarPort(Protocol):
    async def get_holiday_dates(
        self, company_id: uuid.UUID, branch_id: uuid.UUID | None, start: date, end: date
    ) -> set[date]:
        """Return the set of dates that are company/branch holidays within [start, end]."""
        ...


class NullHolidayCalendarAdapter:
    """Default no-op adapter used until the Holiday module is wired in.
    Returns no holidays, so working-day calculation falls back to
    weekend-only exclusion. Swapped for the real adapter in DI config."""

    async def get_holiday_dates(
        self, company_id: uuid.UUID, branch_id: uuid.UUID | None, start: date, end: date
    ) -> set[date]:
        return set()


# ---------------------------------------------------------------------------
# Employee Directory — resolves an approval-chain role to a concrete approver
# ---------------------------------------------------------------------------

class EmployeeDirectoryPort(Protocol):
    async def resolve_role(
        self, company_id: uuid.UUID, employee_id: uuid.UUID, role: str
    ) -> uuid.UUID | None:
        """Resolve an approver_role ('reporting_manager' | 'hr_manager' |
        'company_admin') to a concrete employee_id for the given requester.
        Return None if no one qualifies — the caller turns that into
        ApproverResolutionFailed rather than silently skipping the step."""
        ...

    async def get_gender(self, company_id: uuid.UUID, employee_id: uuid.UUID) -> str | None:
        ...

    async def get_branch_id(self, company_id: uuid.UUID, employee_id: uuid.UUID) -> uuid.UUID | None:
        ...


class DefaultEmployeeDirectoryAdapter:
    """
    Concrete adapter against the Employee Management module (Phase 1).

    ASSUMED SCHEMA — adjust the column/table names below to match the real
    `employees` table once available; this is written against the shape
    implied elsewhere in this codebase (employees.company_id, .gender,
    .branch_id, plus org-chart/role columns that are a reasonable default
    for an HRMS but were not present in the uploaded module):

        employees(id, company_id, branch_id, gender,
                  reporting_manager_id UUID NULL,
                  role VARCHAR NULL,          -- e.g. 'hr_manager', 'company_admin'
                  is_active BOOLEAN)

    If the real Employee module models these differently (e.g. role via a
    separate `employee_roles` join table), only this adapter needs to
    change — the Leave service, router, and tests are unaffected because
    they depend on EmployeeDirectoryPort, not on this class.
    """

    def __init__(self, session):
        self.session = session

    async def resolve_role(self, company_id, employee_id, role):
        from sqlalchemy import select
        from app.modules.employee.models.employee import Employee  # Phase 1 module

        if role == "reporting_manager":
            from sqlalchemy.orm import aliased

            manager = aliased(Employee)
            stmt = (
                select(manager.id)
                .join(Employee, Employee.reporting_manager_id == manager.id)
                .where(
                    Employee.id == employee_id,
                    Employee.company_id == company_id,
                    manager.company_id == company_id,
                    manager.is_active.is_(True),
                )
            )
            return (await self.session.execute(stmt)).scalar_one_or_none()

        if role in ("hr_manager", "company_admin"):
            from sqlalchemy import or_
            stmt = (
                select(Employee.id)
                .where(
                    Employee.company_id == company_id,
                    or_(Employee.role == role, Employee.roles.any(role)),
                    Employee.is_active.is_(True),
                )
                .order_by(Employee.id)  # deterministic pick if multiple qualify
                .limit(1)
            )
            return (await self.session.execute(stmt)).scalar_one_or_none()

        return None

    async def get_gender(self, company_id, employee_id):
        from sqlalchemy import select
        from app.modules.employee.models.employee import Employee

        stmt = select(Employee.gender).where(Employee.id == employee_id, Employee.company_id == company_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_branch_id(self, company_id, employee_id):
        from sqlalchemy import select
        from app.modules.employee.models.employee import Employee

        stmt = select(Employee.branch_id).where(Employee.id == employee_id, Employee.company_id == company_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()


# ---------------------------------------------------------------------------
# Attendance — the "-> Attendance Update" step of the required workflow
# ---------------------------------------------------------------------------

class AttendanceUpdatePort(Protocol):
    async def mark_leave(
        self,
        company_id: uuid.UUID,
        employee_id: uuid.UUID,
        start_date: date,
        end_date: date,
        leave_type_code: str,
        duration_type: str,
    ) -> None:
        """Mark the date range as 'on leave' in Attendance so it is excluded
        from absent/late calculations. Must be idempotent — re-approval
        replays (e.g. after a transient failure/retry) should not error."""
        ...

    async def unmark_leave(
        self, company_id: uuid.UUID, employee_id: uuid.UUID, start_date: date, end_date: date
    ) -> None:
        """Called on cancellation of a previously-approved application."""
        ...


class NullAttendanceUpdateAdapter:
    """Logs and no-ops. Wired until the Attendance module exposes this port;
    using this instead of leaving the call out entirely means the call site
    in leave_service.py stays exercised by tests and doesn't bit-rot."""

    async def mark_leave(self, *args, **kwargs) -> None:
        return None

    async def unmark_leave(self, *args, **kwargs) -> None:
        return None


# ---------------------------------------------------------------------------
# Payroll bridge — unpaid leave must feed the Leave Deduction calculator
# ---------------------------------------------------------------------------

class PayrollLeavePort(Protocol):
    async def invalidate_leave_change(
        self, company_id: uuid.UUID, employee_id: uuid.UUID, start_date: date, end_date: date
    ) -> None:
        """Invalidate calculated payroll snapshots affected by an approved leave change."""
        ...

    async def flag_unpaid_leave(
        self,
        company_id: uuid.UUID,
        employee_id: uuid.UUID,
        start_date: date,
        end_date: date,
        total_days,
    ) -> None:
        """Record unpaid leave days so the next payroll run's
        LeaveDeductionCalculator (see payroll module) picks them up.
        Paid leave types never call this."""
        ...

    async def unflag_unpaid_leave(
        self, company_id: uuid.UUID, employee_id: uuid.UUID, start_date: date, end_date: date
    ) -> None:
        """Called on cancellation of a previously-approved unpaid application,
        provided the originating payroll run has not yet been finalized —
        the payroll module itself is the source of truth on whether that's
        still possible and should raise/ignore accordingly."""
        ...


class NullPayrollLeaveAdapter:
    async def invalidate_leave_change(self, *args, **kwargs) -> None:
        return None

    async def flag_unpaid_leave(self, *args, **kwargs) -> None:
        return None

    async def unflag_unpaid_leave(self, *args, **kwargs) -> None:
        return None


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

class NotificationPort(Protocol):
    async def notify(self, employee_id: uuid.UUID, event: str, payload: dict) -> None:
        ...


class NullNotificationAdapter:
    async def notify(self, employee_id: uuid.UUID, event: str, payload: dict) -> None:
        return None
