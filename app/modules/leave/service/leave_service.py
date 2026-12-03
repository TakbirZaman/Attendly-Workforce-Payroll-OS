from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.modules.leave.exceptions import (
    ApproverResolutionFailed,
    ExceedsMaxConsecutiveDays,
    InsufficientLeaveBalance,
    InvalidHalfDayRequest,
    InvalidLeaveNotice,
    LeaveApplicationNotActionable,
    LeaveApplicationNotFound,
    LeaveGenderRestricted,
    LeaveTypeNotFound,
    MissingDocumentProof,
    OverlappingLeaveApplication,
    UnauthorizedApprover,
)
from app.modules.leave.models.leave import (
    AccrualFrequency,
    LeaveApplication,
    LeaveApplicationStatus,
    LeaveBalance,
    LeaveDurationType,
    LeaveType,
)
from app.modules.leave.ports import (
    AttendanceUpdatePort,
    EmployeeDirectoryPort,
    HolidayCalendarPort,
    NotificationPort,
    NullAttendanceUpdateAdapter,
    NullHolidayCalendarAdapter,
    NullNotificationAdapter,
    NullPayrollLeaveAdapter,
    PayrollLeavePort,
)
from app.modules.leave.repository.leave_repository import LeaveRepository

# Default 5 leave types the platform ships with (matches the product spec:
# Casual / Sick / Annual / Unpaid / Maternity). Tenants can edit, deactivate,
# or add more via POST /leave/types — this is only the initial seed applied
# at tenant provisioning time (see seed_default_leave_types below).
DEFAULT_LEAVE_TYPES: list[dict] = [
    dict(code="CL", name="Casual Leave", max_days_per_year=10, max_consecutive_days=3,
         accrual_frequency=AccrualFrequency.YEARLY, accrual_rate=Decimal("10"),
         carry_forward_allowed=False, is_paid=True, min_days_notice=1),
    dict(code="SL", name="Sick Leave", max_days_per_year=14, max_consecutive_days=None,
         accrual_frequency=AccrualFrequency.YEARLY, accrual_rate=Decimal("14"),
         carry_forward_allowed=False, is_paid=True, min_days_notice=0,
         requires_document_proof=True),  # enforced beyond a threshold — see notes in schema
    dict(code="EL", name="Annual Leave", max_days_per_year=18, max_consecutive_days=15,
         accrual_frequency=AccrualFrequency.MONTHLY, accrual_rate=Decimal("1.5"),
         carry_forward_allowed=True, max_carry_forward_days=10, is_paid=True, min_days_notice=7),
    dict(code="UL", name="Unpaid Leave", max_days_per_year=0, max_consecutive_days=None,
         accrual_frequency=AccrualFrequency.NONE, is_paid=False, min_days_notice=3),
    dict(code="ML", name="Maternity Leave", max_days_per_year=112, max_consecutive_days=112,
         accrual_frequency=AccrualFrequency.NONE, is_paid=True, min_days_notice=14,
         gender_restriction="female"),
]


class LeaveService:
    """
    Encapsulates all Leave module business rules. The API layer only
    translates HTTP <-> service calls; repositories only do persistence.
    All rule violations raise typed LeaveDomainError subclasses, mapped to
    HTTP status codes by a FastAPI exception handler (see api/leave_router.py).
    """

    def __init__(
        self,
        repo: LeaveRepository,
        holiday_port: HolidayCalendarPort | None = None,
        employee_port: EmployeeDirectoryPort | None = None,
        attendance_port: AttendanceUpdatePort | None = None,
        payroll_port: PayrollLeavePort | None = None,
        notification_port: NotificationPort | None = None,
    ):
        self.repo = repo
        self.holiday_port = holiday_port or NullHolidayCalendarAdapter()
        # employee_port has no safe default (resolving approvers is required
        # for the module to function) — the DI composition root must supply
        # DefaultEmployeeDirectoryAdapter(session) or a real equivalent.
        self.employee_port = employee_port
        self.attendance_port = attendance_port or NullAttendanceUpdateAdapter()
        self.payroll_port = payroll_port or NullPayrollLeaveAdapter()
        self.notification_port = notification_port or NullNotificationAdapter()

    # ---------- Working day calculation ----------

    async def calculate_working_days(
        self,
        company_id: uuid.UUID,
        branch_id: uuid.UUID | None,
        start_date: date,
        end_date: date,
        duration_type: LeaveDurationType,
    ) -> Decimal:
        """
        Count leave days excluding weekends (Fri/Sat per BD convention -
        adjust per company work-week config in production) and holidays.
        Half-day applications must span a single day that is itself a
        working day (fixed during merge — the original upload accepted a
        half-day request on a holiday/weekend without complaint, which
        would silently create a leave record for a day the employee was
        never scheduled to work).
        """
        holiday_dates = await self.holiday_port.get_holiday_dates(company_id, branch_id, start_date, end_date)
        weekend_days = {4, 5}  # Friday=4, Saturday=5 (0=Monday) — company-configurable in production

        if duration_type in (LeaveDurationType.FIRST_HALF, LeaveDurationType.SECOND_HALF):
            if start_date != end_date:
                raise InvalidHalfDayRequest("Half-day leave must have identical start_date and end_date")
            if start_date.weekday() in weekend_days or start_date in holiday_dates:
                raise InvalidHalfDayRequest("Cannot request half-day leave on a holiday or weekend")
            return Decimal("0.5")

        total = Decimal("0")
        current = start_date
        while current <= end_date:
            if current.weekday() not in weekend_days and current not in holiday_dates:
                total += 1
            current += timedelta(days=1)
        return total

    # ---------- Application ----------

    async def apply_for_leave(
        self,
        company_id: uuid.UUID,
        employee_id: uuid.UUID,
        employee_branch_id: uuid.UUID | None,
        employee_gender: str | None,
        leave_type_id: uuid.UUID,
        start_date: date,
        end_date: date,
        duration_type: LeaveDurationType,
        reason: str,
        document_url: str | None,
    ) -> LeaveApplication:
        # Serialize concurrent submissions for this employee before any
        # read that later informs a write (overlap check, balance check).
        # See LeaveRepository.acquire_employee_leave_lock for why this is
        # necessary — added during the merge/hardening pass.
        await self.repo.acquire_employee_leave_lock(employee_id)

        leave_type = await self.repo.get_leave_type(company_id, leave_type_id)
        if not leave_type or not leave_type.is_active:
            raise LeaveTypeNotFound(f"Leave type {leave_type_id} not found or inactive")

        if leave_type.gender_restriction and leave_type.gender_restriction != employee_gender:
            raise LeaveGenderRestricted(
                f"{leave_type.name} is restricted to {leave_type.gender_restriction} employees"
            )

        if leave_type.requires_document_proof and not document_url:
            raise MissingDocumentProof(f"{leave_type.name} requires supporting document proof")

        notice_days = (start_date - date.today()).days
        if notice_days < leave_type.min_days_notice:
            raise InvalidLeaveNotice(
                f"{leave_type.name} requires at least {leave_type.min_days_notice} days advance notice"
            )

        overlapping = await self.repo.list_overlapping_applications(
            company_id, employee_id, start_date, end_date
        )
        if overlapping:
            raise OverlappingLeaveApplication(
                "An active or pending leave application already covers part of this date range"
            )

        total_days = await self.calculate_working_days(
            company_id, employee_branch_id, start_date, end_date, duration_type
        )

        if leave_type.max_consecutive_days and total_days > leave_type.max_consecutive_days:
            raise ExceedsMaxConsecutiveDays(
                f"{leave_type.name} cannot exceed {leave_type.max_consecutive_days} consecutive days per request"
            )

        year = start_date.year
        if leave_type.is_paid:
            # Lock the balance row for the rest of this transaction so a
            # second concurrent application for the same employee/type/year
            # can't also pass this check against the same stale snapshot.
            balance = await self.repo.get_balance(company_id, employee_id, leave_type_id, year, for_update=True)
            available = balance.available_days if balance else Decimal("0")
            if available < total_days:
                raise InsufficientLeaveBalance(
                    f"Insufficient {leave_type.name} balance: {available} available, {total_days} requested"
                )

        chain = await self.repo.get_approval_chain(company_id, leave_type_id)
        if not chain:
            raise ApproverResolutionFailed(
                "No approval chain is configured for this leave type or company."
            )

        application = await self.repo.create_application(
            company_id=company_id,
            employee_id=employee_id,
            leave_type_id=leave_type_id,
            start_date=start_date,
            end_date=end_date,
            duration_type=duration_type,
            total_days=total_days,
            reason=reason,
            document_url=document_url,
            status=LeaveApplicationStatus.PENDING,
            current_approval_level=1,
        )

        # Build the approval chain snapshot at application time (policy changes
        # later should not retroactively alter an in-flight application).
        first_approver_id: uuid.UUID | None = None
        # Ensure relationship is loaded list before appending (fixes async lazy-load bug #4)
        if not hasattr(application, "approval_steps") or application.approval_steps is None:
            application.approval_steps = []
        for step_config in chain:
            approver_id = await self._resolve_approver(
                company_id, employee_id, step_config.approver_role
            )
            step = await self.repo.create_approval_step(
                leave_application_id=application.id,
                level=step_config.level,
                approver_id=approver_id,
                status=LeaveApplicationStatus.PENDING,
            )
            # Keep in-memory relationship in sync to avoid lazy load on return
            application.approval_steps.append(step)
            if step_config.level == 1:
                first_approver_id = approver_id

        if first_approver_id:
            await self.notification_port.notify(
                first_approver_id,
                "leave_application_submitted",
                {"application_id": str(application.id), "employee_id": str(employee_id)},
            )

        return application

    async def _resolve_approver(self, company_id: uuid.UUID, employee_id: uuid.UUID, role: str) -> uuid.UUID:
        """
        Resolve an approver_role (e.g. 'reporting_manager', 'hr_manager') to
        a concrete employee_id via EmployeeDirectoryPort.

        Fixed during merge: the original upload raised NotImplementedError
        unconditionally here, which meant every apply_for_leave() call with
        a non-empty approval chain (i.e. every real call) failed. This now
        delegates to the injected port and raises a typed, 422 domain error
        — not a bare NotImplementedError/500 — when a role genuinely can't
        be resolved (e.g. an employee with no reporting manager on file).
        """
        if self.employee_port is None:
            raise ApproverResolutionFailed(
                "No EmployeeDirectoryPort configured — wire DefaultEmployeeDirectoryAdapter "
                "(or an equivalent) at the DI composition root."
            )
        approver_id = await self.employee_port.resolve_role(company_id, employee_id, role)
        if approver_id is None:
            raise ApproverResolutionFailed(
                f"Could not resolve an approver for role '{role}' — check the employee's "
                f"reporting manager and the company's HR/admin role assignments."
            )
        return approver_id

    async def decide_step(
        self,
        company_id: uuid.UUID,
        application_id: uuid.UUID,
        approver_id: uuid.UUID,
        approve: bool,
        comment: str | None,
    ) -> LeaveApplication:
        application = await self.repo.get_application(company_id, application_id, for_update=True)
        if not application:
            raise LeaveApplicationNotFound(f"Leave application {application_id} not found")

        if application.status != LeaveApplicationStatus.PENDING:
            raise LeaveApplicationNotActionable(
                f"Application is in status '{application.status.value}', cannot be actioned"
            )

        current_step = next(
            (s for s in application.approval_steps if s.level == application.current_approval_level), None
        )
        if not current_step or current_step.approver_id != approver_id:
            raise UnauthorizedApprover("You are not the approver for the current approval level")

        current_step.status = (
            LeaveApplicationStatus.APPROVED if approve else LeaveApplicationStatus.REJECTED
        )
        current_step.comment = comment
        current_step.acted_at = datetime.utcnow()

        if not approve:
            application.status = LeaveApplicationStatus.REJECTED
            application.decided_at = datetime.utcnow()
            await self.repo.session.flush()
            await self.notification_port.notify(
                application.employee_id, "leave_application_rejected", {"application_id": str(application.id)}
            )
            return application

        next_step = next(
            (s for s in application.approval_steps if s.level == application.current_approval_level + 1),
            None,
        )
        if next_step:
            application.current_approval_level += 1
            await self.repo.session.flush()
            await self.notification_port.notify(
                next_step.approver_id,
                "leave_application_submitted",
                {"application_id": str(application.id), "employee_id": str(application.employee_id)},
            )
            return application

        # Final approval — this is the "-> Attendance Update" step of the
        # required workflow (Employee -> Leave Request -> HR Approval ->
        # Attendance Update). The original upload stopped one step short of
        # this: it debited the balance but never called Attendance or
        # Payroll, so an approved leave never actually showed up as leave
        # anywhere outside this module.
        application.status = LeaveApplicationStatus.APPROVED
        application.decided_at = datetime.utcnow()

        leave_type = await self.repo.get_leave_type(company_id, application.leave_type_id)
        await self.payroll_port.invalidate_leave_change(
            company_id, application.employee_id, application.start_date, application.end_date
        )
        await self._debit_balance(application, leave_type)

        await self.attendance_port.mark_leave(
            company_id=company_id,
            employee_id=application.employee_id,
            start_date=application.start_date,
            end_date=application.end_date,
            leave_type_code=leave_type.code,
            duration_type=application.duration_type.value,
        )

        if not leave_type.is_paid:
            await self.payroll_port.flag_unpaid_leave(
                company_id=company_id,
                employee_id=application.employee_id,
                start_date=application.start_date,
                end_date=application.end_date,
                total_days=application.total_days,
            )

        await self.repo.session.flush()
        await self.notification_port.notify(
            application.employee_id, "leave_application_approved", {"application_id": str(application.id)}
        )
        return application

    async def escalate_application(
        self, company_id: uuid.UUID, application: LeaveApplication
    ) -> bool:
        """Move a pending application to its already-snapshotted next approver."""
        if application.company_id != company_id or application.status != LeaveApplicationStatus.PENDING:
            return False

        current_step = next(
            (step for step in application.approval_steps
             if step.level == application.current_approval_level
             and step.status == LeaveApplicationStatus.PENDING),
            None,
        )
        if current_step is None:
            return False

        next_step = next(
            (step for step in application.approval_steps
             if step.level == application.current_approval_level + 1),
            None,
        )
        # Do not silently skip a final approver or fabricate an approval chain.
        if next_step is None:
            return False

        current_step.status = LeaveApplicationStatus.ESCALATED
        current_step.acted_at = datetime.utcnow()
        application.current_approval_level += 1
        await self.repo.session.flush()
        await self.notification_port.notify(
            next_step.approver_id,
            "leave_approval_escalated",
            {"application_id": str(application.id), "employee_id": str(application.employee_id)},
        )
        return True

    async def cancel_application(
        self, company_id: uuid.UUID, application_id: uuid.UUID, employee_id: uuid.UUID
    ) -> LeaveApplication:
        application = await self.repo.get_application(company_id, application_id, for_update=True)
        if not application or application.employee_id != employee_id:
            raise LeaveApplicationNotFound(f"Leave application {application_id} not found")

        if application.status not in (LeaveApplicationStatus.PENDING, LeaveApplicationStatus.APPROVED):
            raise LeaveApplicationNotActionable("Only pending or approved applications can be cancelled")

        was_approved = application.status == LeaveApplicationStatus.APPROVED
        application.status = LeaveApplicationStatus.CANCELLED
        application.cancelled_at = datetime.utcnow()

        if was_approved:
            leave_type = await self.repo.get_leave_type(company_id, application.leave_type_id)
            await self.payroll_port.invalidate_leave_change(
                company_id, application.employee_id, application.start_date, application.end_date
            )
            await self._credit_balance_back(application, leave_type)
            await self.attendance_port.unmark_leave(
                company_id, application.employee_id, application.start_date, application.end_date
            )
            if not leave_type.is_paid:
                await self.payroll_port.unflag_unpaid_leave(
                    company_id, application.employee_id, application.start_date, application.end_date
                )

        await self.repo.session.flush()
        return application

    async def _debit_balance(self, application: LeaveApplication, leave_type: LeaveType) -> None:
        if not leave_type.is_paid:
            return
        # Locked: two applications for the same employee/type/year cannot
        # both reach here concurrently and double-debit — the advisory lock
        # in apply_for_leave covers submission, this lock covers the
        # separate approval transaction.
        balance = await self.repo.get_balance(
            application.company_id, application.employee_id, application.leave_type_id,
            application.start_date.year, for_update=True,
        )
        if balance:
            balance.used_days += application.total_days
            balance.available_days -= application.total_days

    async def _credit_balance_back(self, application: LeaveApplication, leave_type: LeaveType) -> None:
        if not leave_type.is_paid:
            return
        balance = await self.repo.get_balance(
            application.company_id, application.employee_id, application.leave_type_id,
            application.start_date.year, for_update=True,
        )
        if balance:
            balance.used_days -= application.total_days
            balance.available_days += application.total_days

    # ---------- Accrual engine (invoked by Celery beat, monthly/yearly) ----------

    async def run_accrual_for_company(self, company_id: uuid.UUID, year: int, as_of: date) -> int:
        """
        Credits accrued_days onto every LeaveBalance row for the tenant per
        its LeaveType's accrual_frequency/accrual_rate. Idempotent per
        calendar month via last_accrual_run_at check. Returns count updated.
        """
        balances = await self.repo.list_all_balances_for_accrual(company_id, year)
        updated = 0
        for balance in balances:
            leave_type = await self.repo.get_leave_type(company_id, balance.leave_type_id)
            if not leave_type or leave_type.accrual_frequency == AccrualFrequency.NONE:
                continue

            if balance.last_accrual_run_at and balance.last_accrual_run_at.date().month == as_of.month \
                    and balance.last_accrual_run_at.date().year == as_of.year:
                continue  # already accrued this period

            if leave_type.accrual_frequency == AccrualFrequency.MONTHLY:
                credit = leave_type.accrual_rate
            elif leave_type.accrual_frequency == AccrualFrequency.YEARLY:
                credit = leave_type.accrual_rate if as_of.month == 1 else Decimal("0")
            else:
                credit = Decimal("0")

            if credit <= 0:
                continue

            projected_total = balance.accrued_days + credit + balance.opening_balance + balance.carried_forward_days
            cap = Decimal(leave_type.max_days_per_year)
            if leave_type.max_days_per_year and projected_total > cap:
                credit = max(Decimal("0"), cap - (balance.accrued_days + balance.opening_balance + balance.carried_forward_days))

            balance.accrued_days += credit
            balance.available_days += credit
            balance.last_accrual_run_at = datetime.utcnow()
            updated += 1

        return updated

    async def initialize_yearly_balances(self, company_id: uuid.UUID, employee_id: uuid.UUID, year: int) -> list[LeaveBalance]:
        """Called on employee join / year rollover to seed balance rows for every active leave type."""
        leave_types = await self.repo.list_leave_types(company_id, active_only=True)
        created = []
        for lt in leave_types:
            existing = await self.repo.get_balance(company_id, employee_id, lt.id, year)
            if existing:
                created.append(existing)
                continue
            carried = Decimal("0")
            if lt.carry_forward_allowed and year > 1:
                prev = await self.repo.get_balance(company_id, employee_id, lt.id, year - 1)
                if prev:
                    carried = min(prev.available_days, Decimal(lt.max_carry_forward_days))
            balance = await self.repo.create_balance(
                company_id=company_id,
                employee_id=employee_id,
                leave_type_id=lt.id,
                year=year,
                opening_balance=Decimal("0"),
                accrued_days=Decimal("0"),
                used_days=Decimal("0"),
                carried_forward_days=carried,
                encashed_days=Decimal("0"),
                available_days=carried,
            )
            created.append(balance)
        return created

    # ---------- Tenant provisioning hook (added during merge) --------------

    async def replace_approval_chain(
        self, company_id: uuid.UUID, leave_type_id: uuid.UUID | None, steps: list[dict]
    ):
        if leave_type_id is not None:
            leave_type = await self.repo.get_leave_type(company_id, leave_type_id)
            if leave_type is None:
                raise LeaveTypeNotFound(f"Leave type {leave_type_id} not found")
        levels = [int(step["level"]) for step in steps]
        if levels != list(range(1, len(steps) + 1)):
            raise ValueError("Approval levels must be sequential starting at 1.")
        allowed_roles = {"reporting_manager", "hr_manager", "company_admin"}
        if any(step.get("approver_role") not in allowed_roles for step in steps):
            raise ValueError("Approval role must be reporting_manager, hr_manager or company_admin.")
        return await self.repo.replace_approval_chain(company_id, leave_type_id, steps)

    async def seed_default_leave_types(self, company_id: uuid.UUID) -> list[LeaveType]:
        """
        Creates the 5 default leave types (Casual/Sick/Annual/Unpaid/
        Maternity) for a newly provisioned tenant. Call this once from the
        tenant-provisioning Celery task (see 01_ARCHITECTURE.md §2 "Tenant
        provisioning") right after running this module's migrations for the
        new tenant — not on every request. Skips any code that already
        exists for the company, so it is safe to call more than once.
        """
        created = []
        for defaults in DEFAULT_LEAVE_TYPES:
            existing = await self.repo.get_leave_type_by_code(company_id, defaults["code"])
            if existing:
                created.append(existing)
                continue
            created.append(await self.repo.create_leave_type(company_id=company_id, **defaults))
        return created
