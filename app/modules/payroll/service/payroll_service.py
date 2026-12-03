"""Database-backed monthly payroll orchestration."""
import calendar
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.attendance.models.attendance import AttendanceRecord
from app.modules.employee.models.employee import Employee
from app.modules.leave.models.leave import LeaveApplication, LeaveApplicationStatus, LeaveType
from app.modules.payroll.engine import (
    AttendanceSummary, BonusInput, LateDeductionPolicy, LeaveSummary,
    LoanDeductionInput, OvertimeInput, PayrollCalculationInput, PayrollEngine,
    SalaryStructure as EngineSalaryStructure, SalaryType, TaxSlab,
)
from app.modules.payroll.models.payroll import (
    PayrollAdjustment, PayrollRun, PayrollRunItem, PayrollTaxSlab, SalaryStructure, UnpaidLeaveAdjustment,
)


def working_days_between(start: date, end: date) -> int:
    days = 0
    current = start
    while current <= end:
        if current.weekday() not in (4, 5):
            days += 1
        current += timedelta(days=1)
    return days


def prorated_leave_days(start: date, end: date, total_days: Decimal, period_start: date, period_end: date) -> Decimal:
    overlap_start = max(start, period_start)
    overlap_end = min(end, period_end)
    if overlap_start > overlap_end:
        return Decimal("0")
    if start >= period_start and end <= period_end:
        return Decimal(total_days)
    overlap = Decimal(working_days_between(overlap_start, overlap_end))
    full = Decimal(max(working_days_between(start, end), 1))
    return min(Decimal(total_days), overlap * Decimal(total_days) / full)


async def invalidate_calculated_runs(session: AsyncSession, company_id, employee_id=None, start_date=None, end_date=None):
    statement = select(PayrollRun).where(
        PayrollRun.company_id == company_id,
        PayrollRun.status == "calculated",
    )
    if start_date is not None and end_date is not None:
        statement = statement.where(
            PayrollRun.period_start <= end_date,
            PayrollRun.period_end >= start_date,
        )
    if employee_id is not None:
        statement = statement.join(
            PayrollRunItem, PayrollRunItem.payroll_run_id == PayrollRun.id
        ).where(PayrollRunItem.employee_id == employee_id)
    runs = (await session.execute(statement.with_for_update())).scalars().unique().all()
    for run in runs:
        await session.execute(delete(PayrollRunItem).where(PayrollRunItem.payroll_run_id == run.id))
        run.status = "draft"
        run.calculated_at = None
    await session.flush()


class PayrollService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.engine = PayrollEngine()

    async def save_salary_structure(self, company_id, employee_id, fields):
        employee = (await self.session.execute(select(Employee).where(
            Employee.id == employee_id,
            Employee.company_id == company_id,
            Employee.is_active.is_(True),
        ))).scalar_one_or_none()
        if employee is None:
            raise LookupError("Employee not found.")
        values = dict(fields)
        values["allowances"] = {
            str(key): str(Decimal(str(value)))
            for key, value in (values.get("allowances") or {}).items()
        }
        structure = (await self.session.execute(select(SalaryStructure).where(
            SalaryStructure.company_id == company_id,
            SalaryStructure.employee_id == employee_id,
        ))).scalar_one_or_none()
        if structure is None:
            structure = SalaryStructure(company_id=company_id, employee_id=employee_id, **values)
            self.session.add(structure)
        else:
            for key, value in values.items():
                setattr(structure, key, value)
            structure.is_active = True
        await self.session.flush()
        await invalidate_calculated_runs(self.session, company_id, employee_id)
        return structure

    async def save_adjustment(self, company_id, employee_id, period_start, period_end, fields):
        last_day = calendar.monthrange(period_start.year, period_start.month)[1]
        if period_start.day != 1 or period_end != date(period_start.year, period_start.month, last_day):
            raise ValueError("Adjustments must target one complete calendar month.")
        run = (await self.session.execute(select(PayrollRun).where(
            PayrollRun.company_id == company_id,
            PayrollRun.period_start == period_start,
            PayrollRun.period_end == period_end,
        ))).scalar_one_or_none()
        if run and run.status in ("calculated", "finalized"):
            raise ValueError("Payroll adjustments are locked after calculation.")
        employee = (await self.session.execute(select(Employee).where(
            Employee.id == employee_id, Employee.company_id == company_id, Employee.is_active.is_(True)
        ))).scalar_one_or_none()
        if employee is None:
            raise LookupError("Employee not found.")
        adjustment = (await self.session.execute(select(PayrollAdjustment).where(
            PayrollAdjustment.company_id == company_id,
            PayrollAdjustment.employee_id == employee_id,
            PayrollAdjustment.period_start == period_start,
            PayrollAdjustment.period_end == period_end,
        ))).scalar_one_or_none()
        values = {key: Decimal(str(value)) for key, value in fields.items() if key != "notes"}
        if any(value < 0 for value in values.values()):
            raise ValueError("Payroll adjustments cannot be negative.")
        if adjustment is None:
            adjustment = PayrollAdjustment(
                company_id=company_id, employee_id=employee_id,
                period_start=period_start, period_end=period_end,
                **values, notes=fields.get("notes"),
            )
            self.session.add(adjustment)
        else:
            for key, value in values.items():
                setattr(adjustment, key, value)
            adjustment.notes = fields.get("notes")
        await self.session.flush()
        return adjustment

    async def replace_tax_slabs(self, company_id, slabs):
        ordered = sorted(slabs, key=lambda item: Decimal(str(item["min_income"])))
        previous_max = None
        for index, slab in enumerate(ordered):
            lower = Decimal(str(slab["min_income"]))
            upper = Decimal(str(slab["max_income"])) if slab.get("max_income") is not None else None
            rate = Decimal(str(slab["rate_pct"]))
            if lower < 0 or not 0 <= rate <= 100 or (upper is not None and upper <= lower):
                raise ValueError("Invalid tax slab range or rate.")
            if index == 0 and lower != 0:
                raise ValueError("Tax slabs must start at zero income.")
            if index and previous_max != lower:
                raise ValueError("Tax slab ranges must be contiguous without gaps or overlaps.")
            if index < len(ordered) - 1 and upper is None:
                raise ValueError("Only the final tax slab may have an open-ended upper range.")
            if index == len(ordered) - 1 and upper is not None:
                raise ValueError("The final tax slab must be open-ended.")
            previous_max = upper
        await self.session.execute(delete(PayrollTaxSlab).where(PayrollTaxSlab.company_id == company_id))
        rows = [PayrollTaxSlab(company_id=company_id, **{
            "min_income": Decimal(str(item["min_income"])),
            "max_income": Decimal(str(item["max_income"])) if item.get("max_income") is not None else None,
            "rate_pct": Decimal(str(item["rate_pct"])),
        }) for item in ordered]
        self.session.add_all(rows)
        await self.session.flush()
        await invalidate_calculated_runs(self.session, company_id)
        return rows

    async def list_tax_slabs(self, company_id):
        result = await self.session.execute(select(PayrollTaxSlab).where(
            PayrollTaxSlab.company_id == company_id
        ).order_by(PayrollTaxSlab.min_income))
        return list(result.scalars().all())

    async def create_monthly_run(self, company_id, created_by, period_start, period_end):
        last_day = calendar.monthrange(period_start.year, period_start.month)[1]
        if period_start.day != 1 or period_end != date(period_start.year, period_start.month, last_day):
            raise ValueError("Payroll runs must cover one complete calendar month.")
        existing = (await self.session.execute(select(PayrollRun).where(
            PayrollRun.company_id == company_id,
            PayrollRun.period_start == period_start,
            PayrollRun.period_end == period_end,
        ).with_for_update())).scalar_one_or_none()
        if existing:
            if existing.status == "finalized":
                raise ValueError("This payroll period has already been finalized.")
            if existing.status == "calculated":
                return existing
            return await self.calculate_run(existing)
        run = PayrollRun(
            company_id=company_id,
            period_start=period_start,
            period_end=period_end,
            status="draft",
            created_by=created_by,
        )
        self.session.add(run)
        await self.session.flush()
        return await self.calculate_run(run)

    async def calculate_run(self, run: PayrollRun):
        if run.status == "finalized":
            raise ValueError("Finalized payroll runs cannot be recalculated.")
        await self.session.execute(delete(PayrollRunItem).where(PayrollRunItem.payroll_run_id == run.id))

        employee_rows = await self.session.execute(
            select(Employee, SalaryStructure)
            .join(SalaryStructure, SalaryStructure.employee_id == Employee.id)
            .where(
                Employee.company_id == run.company_id,
                Employee.is_active.is_(True),
                SalaryStructure.company_id == run.company_id,
                SalaryStructure.is_active.is_(True),
            )
        )
        employees = employee_rows.all()
        active_employee_count = (await self.session.execute(
            select(func.count()).select_from(Employee).where(
                Employee.company_id == run.company_id,
                Employee.is_active.is_(True),
            )
        )).scalar_one()
        if not employees:
            raise ValueError("No active employees have salary structures configured.")
        if len(employees) != active_employee_count:
            raise ValueError(
                f"Payroll setup incomplete: {active_employee_count - len(employees)} active employee(s) lack a salary structure."
            )
        tax_rows = await self.list_tax_slabs(run.company_id)
        tax_slabs = [TaxSlab(Decimal(row.min_income), Decimal(row.max_income) if row.max_income is not None else None, Decimal(row.rate_pct)) for row in tax_rows]
        total_working_days = working_days_between(run.period_start, run.period_end)

        for employee, stored in employees:
            attendance_rows = (await self.session.execute(select(AttendanceRecord).where(
                AttendanceRecord.company_id == run.company_id,
                AttendanceRecord.employee_id == employee.id,
                AttendanceRecord.attendance_date >= run.period_start,
                AttendanceRecord.attendance_date <= run.period_end,
            ))).scalars().all()

            present_days = Decimal(sum(
                1 for row in attendance_rows
                if row.status == "present" and row.check_in_at is not None
            )) + Decimal("0.5") * sum(
                1 for row in attendance_rows
                if row.status == "present_half_day_leave" and row.check_in_at is not None
            )
            late_minutes = sum(row.late_minutes for row in attendance_rows)
            overtime_minutes = sum(row.overtime_minutes for row in attendance_rows)
            hours_worked = sum(
                (Decimal(str((row.check_out_at - row.check_in_at).total_seconds())) / Decimal("3600"))
                for row in attendance_rows if row.check_in_at and row.check_out_at
            )

            leave_rows = (await self.session.execute(
                select(LeaveApplication, LeaveType)
                .join(LeaveType, LeaveType.id == LeaveApplication.leave_type_id)
                .where(
                    LeaveApplication.company_id == run.company_id,
                    LeaveApplication.employee_id == employee.id,
                    LeaveApplication.status == LeaveApplicationStatus.APPROVED,
                    LeaveType.is_paid.is_(True),
                    LeaveApplication.start_date <= run.period_end,
                    LeaveApplication.end_date >= run.period_start,
                )
            )).all()
            paid_leave_days = sum((
                prorated_leave_days(app.start_date, app.end_date, Decimal(app.total_days),
                                    run.period_start, run.period_end)
                for app, _leave_type in leave_rows
            ), Decimal("0"))

            unpaid_rows = (await self.session.execute(select(UnpaidLeaveAdjustment).where(
                UnpaidLeaveAdjustment.company_id == run.company_id,
                UnpaidLeaveAdjustment.employee_id == employee.id,
                UnpaidLeaveAdjustment.start_date <= run.period_end,
                UnpaidLeaveAdjustment.end_date >= run.period_start,
            ))).scalars().all()
            unpaid_leave_days = sum((
                prorated_leave_days(row.start_date, row.end_date, Decimal(row.total_days),
                                    run.period_start, run.period_end)
                for row in unpaid_rows
            ), Decimal("0"))

            salary_type = SalaryType(stored.salary_type)
            allowances = {key: Decimal(str(value)) for key, value in (stored.allowances or {}).items()}
            salary = EngineSalaryStructure(
                salary_type=salary_type,
                basic_salary=Decimal(stored.basic_salary),
                hourly_rate=Decimal(stored.hourly_rate) if stored.hourly_rate is not None else None,
                contract_amount=Decimal(stored.contract_amount) if stored.contract_amount is not None else None,
                allowances=allowances,
                pf_applicable=stored.pf_applicable,
                pf_employee_pct=Decimal(stored.pf_employee_pct),
                pf_employer_pct=Decimal(stored.pf_employer_pct),
            )

            if salary_type == SalaryType.MONTHLY:
                per_hour = salary.basic_salary / Decimal(max(total_working_days, 1)) / Decimal("8")
                overtime_amount = per_hour * Decimal(overtime_minutes) / Decimal("60") * Decimal("1.5")
            elif salary_type == SalaryType.HOURLY and salary.hourly_rate is not None:
                overtime_amount = salary.hourly_rate * Decimal(overtime_minutes) / Decimal("60") * Decimal("0.5")
            else:
                overtime_amount = Decimal("0")

            adjustment = (await self.session.execute(select(PayrollAdjustment).where(
                PayrollAdjustment.company_id == run.company_id,
                PayrollAdjustment.employee_id == employee.id,
                PayrollAdjustment.period_start == run.period_start,
                PayrollAdjustment.period_end == run.period_end,
            ))).scalar_one_or_none()
            ad_hoc_bonus = Decimal(adjustment.ad_hoc_bonus) if adjustment else Decimal("0")
            festival_bonus = Decimal(adjustment.festival_bonus) if adjustment else Decimal("0")
            loan_deduction = Decimal(adjustment.loan_deduction) if adjustment else Decimal("0")
            other_deductions = Decimal(adjustment.other_deductions) if adjustment else Decimal("0")

            calc_input = PayrollCalculationInput(
                salary_structure=salary,
                attendance=AttendanceSummary(
                    total_working_days=total_working_days,
                    present_days=present_days,
                    absent_days=max(Decimal("0"), Decimal(total_working_days) - present_days - paid_leave_days - unpaid_leave_days),
                    late_minutes_total=late_minutes,
                    hours_worked=hours_worked,
                ),
                leave=LeaveSummary(paid_leave_days=paid_leave_days, unpaid_leave_days=unpaid_leave_days),
                overtime=OvertimeInput(amount=overtime_amount),
                bonus=BonusInput(ad_hoc_amount=ad_hoc_bonus, festival_bonus_amount=festival_bonus),
                loan=LoanDeductionInput(due_installment_amount=loan_deduction),
                tax_slabs=tax_slabs,
                late_deduction_policy=LateDeductionPolicy(),
                other_deductions=other_deductions,
                periods_per_year=12,
            )
            result = self.engine.calculate(calc_input)
            self.session.add(PayrollRunItem(
                company_id=run.company_id,
                payroll_run_id=run.id,
                employee_id=employee.id,
                gross_salary=result.gross_salary,
                total_deductions=result.total_deductions,
                net_pay=result.net_pay,
                components={
                    "employee_name": employee.name,
                    "employee_email": employee.email,
                    "period_start": run.period_start.isoformat(),
                    "period_end": run.period_end.isoformat(),
                    "currency": "BDT",
                    **result.breakdown,
                    "gross_salary": str(result.gross_salary),
                    "total_deductions": str(result.total_deductions),
                    "net_pay": str(result.net_pay),
                },
            ))

        run.status = "calculated"
        run.calculated_at = datetime.now(timezone.utc)
        await self.session.flush()
        return run

    async def finalize_run(self, company_id, run_id):
        run = (await self.session.execute(select(PayrollRun).where(
            PayrollRun.id == run_id, PayrollRun.company_id == company_id
        ).with_for_update())).scalar_one_or_none()
        if run is None:
            raise LookupError("Payroll run not found.")
        if run.status != "calculated":
            raise ValueError("Only calculated payroll runs can be finalized.")
        run.status = "finalized"
        run.finalized_at = datetime.now(timezone.utc)
        await self.session.flush()
        return run

    async def get_run_items(self, company_id, run_id):
        result = await self.session.execute(select(PayrollRunItem).where(
            PayrollRunItem.company_id == company_id,
            PayrollRunItem.payroll_run_id == run_id,
        ).order_by(PayrollRunItem.employee_id))
        return list(result.scalars().all())

    async def get_my_payslips(self, company_id, employee_id, year, month):
        start = date(year, month, 1)
        end = date(year, month, calendar.monthrange(year, month)[1])
        result = await self.session.execute(
            select(PayrollRunItem, PayrollRun)
            .join(PayrollRun, PayrollRun.id == PayrollRunItem.payroll_run_id)
            .where(
                PayrollRunItem.company_id == company_id,
                PayrollRunItem.employee_id == employee_id,
                PayrollRun.period_start == start,
                PayrollRun.period_end == end,
                PayrollRun.status == "finalized",
            )
        )
        return result.first()


class PayrollLeaveAdapter:
    async def invalidate_leave_change(self, company_id, employee_id, start_date, end_date):
        await invalidate_calculated_runs(
            self.session, company_id, employee_id, start_date, end_date
        )

    """Persists approved unpaid leave as a payroll input in the same DB transaction."""
    def __init__(self, session: AsyncSession):
        self.session = session

    async def flag_unpaid_leave(self, company_id, employee_id, start_date, end_date, total_days):
        existing = (await self.session.execute(select(UnpaidLeaveAdjustment).where(
            UnpaidLeaveAdjustment.company_id == company_id,
            UnpaidLeaveAdjustment.employee_id == employee_id,
            UnpaidLeaveAdjustment.start_date == start_date,
            UnpaidLeaveAdjustment.end_date == end_date,
        ))).scalar_one_or_none()
        await invalidate_calculated_runs(
            self.session, company_id, employee_id, start_date, end_date
        )
        if existing is None:
            self.session.add(UnpaidLeaveAdjustment(
                company_id=company_id, employee_id=employee_id,
                start_date=start_date, end_date=end_date, total_days=total_days,
            ))
        else:
            existing.total_days = total_days
        await self.session.flush()

    async def unflag_unpaid_leave(self, company_id, employee_id, start_date, end_date):
        overlap = (await self.session.execute(select(PayrollRun.id)
            .join(PayrollRunItem, PayrollRunItem.payroll_run_id == PayrollRun.id)
            .where(
                PayrollRun.company_id == company_id,
                PayrollRunItem.employee_id == employee_id,
                PayrollRun.status == "finalized",
                PayrollRun.period_start <= end_date,
                PayrollRun.period_end >= start_date,
            ).limit(1))).scalar_one_or_none()
        if overlap:
            raise ValueError("Cannot cancel unpaid leave already included in a finalized payroll run.")
        await invalidate_calculated_runs(
            self.session, company_id, employee_id, start_date, end_date
        )
        await self.session.execute(delete(UnpaidLeaveAdjustment).where(
            UnpaidLeaveAdjustment.company_id == company_id,
            UnpaidLeaveAdjustment.employee_id == employee_id,
            UnpaidLeaveAdjustment.start_date == start_date,
            UnpaidLeaveAdjustment.end_date == end_date,
        ))
