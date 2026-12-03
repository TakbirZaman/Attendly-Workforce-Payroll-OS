"""
Payroll Formula Engine
=======================
app/modules/payroll/engine.py

Implements the calculation pipeline described in 01_ARCHITECTURE.md §3.
Design: Strategy pattern per salary type (Monthly / Hourly / Contract), a
composable list of DeductionCalculators, and a single PayrollCalculationResult
that is snapshotted verbatim into payroll_run_items — nothing here mutates
attendance/leave source data.

Dependencies (this module only): pure Python + Decimal. No ORM imports here —
data is passed in as plain dataclasses so the engine is independently unit
testable and safe to run inside a Celery worker without a live DB session
mid-calculation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Optional

TWOPLACES = Decimal("0.01")


def money(value) -> Decimal:
    """Round to 2 decimal places using standard half-up rounding — required
    for financial figures; never leave banker's rounding (Python default) in
    a payroll codepath, it produces small but real payslip discrepancies."""
    return Decimal(value).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


class SalaryType(str, Enum):
    MONTHLY = "monthly"
    HOURLY = "hourly"
    CONTRACT = "contract"


# ---------------------------------------------------------------------------
# Input data contracts (assembled by the orchestrator from Attendance/Leave/
# Employee/Loan services before invoking the engine — see PayrollOrchestrator)
# ---------------------------------------------------------------------------

@dataclass
class AttendanceSummary:
    total_working_days: int          # working days in the period per branch calendar
    present_days: Decimal            # includes half-days as 0.5
    absent_days: Decimal
    late_minutes_total: int
    hours_worked: Decimal            # for hourly salary type


@dataclass
class LeaveSummary:
    paid_leave_days: Decimal
    unpaid_leave_days: Decimal


@dataclass
class SalaryStructure:
    salary_type: SalaryType
    basic_salary: Decimal
    hourly_rate: Optional[Decimal]
    contract_amount: Optional[Decimal]
    allowances: dict[str, Decimal]           # {"hra": Decimal("5000"), ...}
    pf_applicable: bool
    pf_employee_pct: Decimal
    pf_employer_pct: Decimal


@dataclass
class TaxSlab:
    min_income: Decimal
    max_income: Optional[Decimal]
    rate_pct: Decimal


@dataclass
class OvertimeInput:
    amount: Decimal          # already computed by the Overtime Engine (see 01_ARCHITECTURE §5)


@dataclass
class BonusInput:
    ad_hoc_amount: Decimal = Decimal("0")
    festival_bonus_amount: Decimal = Decimal("0")


@dataclass
class LoanDeductionInput:
    due_installment_amount: Decimal = Decimal("0")


@dataclass
class LateDeductionPolicy:
    """Config-driven: e.g. every 60 late-minutes beyond a free grace period
    deducts 1 day's pro-rated pay, capped at max_deduction_days per period."""
    grace_minutes_per_period: int = 120
    minutes_per_deduction_unit: int = 60
    deduction_per_unit_days: Decimal = Decimal("0.5")
    max_deduction_days: Decimal = Decimal("3")


@dataclass
class PayrollComponents:
    """The full itemized breakdown persisted to payroll_run_items.line_items."""
    paid_days: Decimal
    basic_salary: Decimal
    allowances_total: Decimal
    overtime_amount: Decimal
    bonus_amount: Decimal
    festival_bonus_amount: Decimal
    gross_salary: Decimal
    tax_amount: Decimal
    pf_employee_amount: Decimal
    pf_employer_amount: Decimal
    loan_deduction: Decimal
    late_deduction: Decimal
    leave_deduction: Decimal
    other_deductions: Decimal
    total_deductions: Decimal
    net_pay: Decimal
    breakdown: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Salary-type strategies: each computes Basic + Gross-before-bonus/OT
# ---------------------------------------------------------------------------

class SalaryStrategy:
    def compute_paid_days(self, attendance: AttendanceSummary, leave: LeaveSummary) -> Decimal:
        return (
            attendance.present_days
            + leave.paid_leave_days
        )

    def compute_basic(
        self, structure: SalaryStructure, attendance: AttendanceSummary, paid_days: Decimal
    ) -> Decimal:
        raise NotImplementedError


class MonthlySalaryStrategy(SalaryStrategy):
    """Basic is fixed per month, pro-rated only for partial-period joiners/
    leavers via (paid_days / total_working_days). Full-period employees with
    paid_days == total_working_days get their exact configured Basic — no
    rounding drift from a needless per-day recomputation."""

    def compute_basic(self, structure, attendance, paid_days) -> Decimal:
        if paid_days >= attendance.total_working_days:
            return money(structure.basic_salary)
        per_day = structure.basic_salary / Decimal(attendance.total_working_days)
        return money(per_day * paid_days)


class HourlySalaryStrategy(SalaryStrategy):
    """Basic == hours_worked * hourly_rate. 'paid_days' here is informational
    only (used for leave-deduction proration); pay is driven by hours."""

    def compute_paid_days(self, attendance, leave) -> Decimal:
        return attendance.present_days + leave.paid_leave_days

    def compute_basic(self, structure, attendance, paid_days) -> Decimal:
        if structure.hourly_rate is None:
            raise ValueError("hourly_rate is required for HOURLY salary type")
        return money(structure.hourly_rate * attendance.hours_worked)


class ContractSalaryStrategy(SalaryStrategy):
    """Fixed contract amount per period, generally not pro-rated by
    attendance (contractors are paid per deliverable/period per their
    agreement) — configurable per tenant if proration is required."""

    def compute_basic(self, structure, attendance, paid_days) -> Decimal:
        if structure.contract_amount is None:
            raise ValueError("contract_amount is required for CONTRACT salary type")
        return money(structure.contract_amount)


_STRATEGIES: dict[SalaryType, SalaryStrategy] = {
    SalaryType.MONTHLY: MonthlySalaryStrategy(),
    SalaryType.HOURLY: HourlySalaryStrategy(),
    SalaryType.CONTRACT: ContractSalaryStrategy(),
}


# ---------------------------------------------------------------------------
# Deduction calculators — each is independently testable and independently
# toggleable per tenant config, composed by the orchestrator below.
# ---------------------------------------------------------------------------

def calculate_tax(taxable_annual_income: Decimal, slabs: list[TaxSlab]) -> Decimal:
    """Apply progressive marginal rates to the income band they describe."""
    if taxable_annual_income <= 0:
        return Decimal("0")
    tax = Decimal("0")
    ordered = sorted(slabs, key=lambda item: item.min_income)
    previous_max = None
    for index, slab in enumerate(ordered):
        if slab.rate_pct < 0 or slab.rate_pct > 100:
            raise ValueError("Tax slab rates must be between 0 and 100 percent.")
        if slab.min_income < 0 or (slab.max_income is not None and slab.max_income <= slab.min_income):
            raise ValueError("Tax slab income ranges are invalid.")
        if index == 0 and slab.min_income != 0:
            raise ValueError("Tax slabs must start at zero income.")
        if index and previous_max != slab.min_income:
            raise ValueError("Tax slab ranges must be contiguous without gaps or overlaps.")
        if index < len(ordered) - 1 and slab.max_income is None:
            raise ValueError("Only the final tax slab may have an open-ended upper range.")
        if index == len(ordered) - 1 and slab.max_income is not None:
            raise ValueError("The final tax slab must be open-ended.")
        upper = slab.max_income if slab.max_income is not None else taxable_annual_income
        taxable_in_band = max(Decimal("0"), min(taxable_annual_income, upper) - slab.min_income)
        tax += taxable_in_band * (slab.rate_pct / Decimal("100"))
        previous_max = slab.max_income
    return money(tax)


def calculate_provident_fund(basic_salary: Decimal, pct: Decimal) -> Decimal:
    return money(basic_salary * (pct / Decimal("100")))


def calculate_late_deduction(
    late_minutes_total: int, per_day_rate: Decimal, policy: LateDeductionPolicy
) -> Decimal:
    chargeable_minutes = max(0, late_minutes_total - policy.grace_minutes_per_period)
    if chargeable_minutes <= 0:
        return Decimal("0")
    units = Decimal(chargeable_minutes) / Decimal(policy.minutes_per_deduction_unit)
    # round UP to whole units — partial breach of a threshold still counts,
    # standard conservative-for-the-employer, transparent-to-employee rule
    import math
    units = Decimal(math.ceil(units))
    deduction_days = min(units * policy.deduction_per_unit_days, policy.max_deduction_days)
    return money(deduction_days * per_day_rate)


def calculate_leave_deduction(unpaid_leave_days: Decimal, per_day_rate: Decimal) -> Decimal:
    return money(unpaid_leave_days * per_day_rate)


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

@dataclass
class PayrollCalculationInput:
    salary_structure: SalaryStructure
    attendance: AttendanceSummary
    leave: LeaveSummary
    overtime: OvertimeInput
    bonus: BonusInput
    loan: LoanDeductionInput
    tax_slabs: list[TaxSlab]
    late_deduction_policy: LateDeductionPolicy
    other_deductions: Decimal = Decimal("0")
    periods_per_year: int = 12


class PayrollEngine:
    """Single entry point used by the Celery task (one call per employee per
    payroll run). Pure function of its inputs — no I/O, no DB session — which
    is what makes payroll runs replayable and unit-testable."""

    def calculate(self, inp: PayrollCalculationInput) -> PayrollComponents:
        if inp.attendance.total_working_days <= 0:
            raise ValueError("total_working_days must be greater than zero.")
        if inp.periods_per_year <= 0 or inp.periods_per_year > 366:
            raise ValueError("periods_per_year must be between 1 and 366.")
        monetary_inputs = [
            inp.salary_structure.basic_salary,
            *inp.salary_structure.allowances.values(),
            inp.overtime.amount,
            inp.bonus.ad_hoc_amount,
            inp.bonus.festival_bonus_amount,
            inp.loan.due_installment_amount,
            inp.other_deductions,
        ]
        if any(value < 0 for value in monetary_inputs):
            raise ValueError("Salary components and deductions cannot be negative.")
        if not Decimal("0") <= inp.salary_structure.pf_employee_pct <= Decimal("100"):
            raise ValueError("Employee provident-fund percentage must be between 0 and 100.")
        if not Decimal("0") <= inp.salary_structure.pf_employer_pct <= Decimal("100"):
            raise ValueError("Employer provident-fund percentage must be between 0 and 100.")

        strategy = _STRATEGIES[inp.salary_structure.salary_type]

        paid_days = strategy.compute_paid_days(inp.attendance, inp.leave)
        basic = strategy.compute_basic(inp.salary_structure, inp.attendance, paid_days)

        allowances_total = money(sum(inp.salary_structure.allowances.values(), Decimal("0")))

        gross = money(
            basic
            + allowances_total
            + inp.overtime.amount
            + inp.bonus.ad_hoc_amount
            + inp.bonus.festival_bonus_amount
        )

        # Per-day rate for deduction purposes is always basic-only (standard
        # practice — allowances typically aren't docked for lateness/unpaid leave,
        # tenant-configurable if that assumption doesn't hold).
        working_days = max(inp.attendance.total_working_days, 1)
        per_day_rate = basic / Decimal(working_days)

        # Tax: annualize the *periodic* taxable gross (gross minus employee PF,
        # which is typically pre-tax) to apply slab rates correctly, then take
        # this period's share. Assumes a monthly period; adjust the multiplier
        # for other payroll cycles (bi-weekly = 26, weekly = 52).
        pf_employee = (
            calculate_provident_fund(basic, inp.salary_structure.pf_employee_pct)
            if inp.salary_structure.pf_applicable
            else Decimal("0")
        )
        pf_employer = (
            calculate_provident_fund(basic, inp.salary_structure.pf_employer_pct)
            if inp.salary_structure.pf_applicable
            else Decimal("0")
        )
        periodic_taxable = gross - pf_employee
        annualized_taxable = periodic_taxable * Decimal(inp.periods_per_year)
        annual_tax = calculate_tax(annualized_taxable, inp.tax_slabs)
        tax_amount = money(annual_tax / Decimal(inp.periods_per_year))

        late_deduction = calculate_late_deduction(
            inp.attendance.late_minutes_total, per_day_rate, inp.late_deduction_policy
        )
        leave_deduction = calculate_leave_deduction(inp.leave.unpaid_leave_days, per_day_rate)

        total_deductions = money(
            tax_amount
            + pf_employee
            + inp.loan.due_installment_amount
            + late_deduction
            + leave_deduction
            + inp.other_deductions
        )

        net_pay = max(Decimal('0'), money(gross - total_deductions))
        unrecovered_deductions = max(Decimal('0'), money(total_deductions - gross))

        breakdown = {
            "paid_days": str(paid_days),
            "working_days": working_days,
            "unrecovered_deductions": str(unrecovered_deductions),
            "per_day_rate": str(per_day_rate.quantize(TWOPLACES)),
            "components": {
                "basic": str(basic),
                "allowances": {k: str(money(v)) for k, v in inp.salary_structure.allowances.items()},
                "overtime": str(inp.overtime.amount),
                "ad_hoc_bonus": str(inp.bonus.ad_hoc_amount),
                "festival_bonus": str(inp.bonus.festival_bonus_amount),
            },
            "deductions": {
                "tax": str(tax_amount),
                "provident_fund_employee": str(pf_employee),
                "provident_fund_employer": str(pf_employer),
                "loan_emi": str(inp.loan.due_installment_amount),
                "late_deduction": str(late_deduction),
                "leave_deduction": str(leave_deduction),
                "other": str(inp.other_deductions),
            },
        }

        return PayrollComponents(
            paid_days=paid_days,
            basic_salary=basic,
            allowances_total=allowances_total,
            overtime_amount=inp.overtime.amount,
            bonus_amount=inp.bonus.ad_hoc_amount,
            festival_bonus_amount=inp.bonus.festival_bonus_amount,
            gross_salary=gross,
            tax_amount=tax_amount,
            pf_employee_amount=pf_employee,
            pf_employer_amount=pf_employer,
            loan_deduction=inp.loan.due_installment_amount,
            late_deduction=late_deduction,
            leave_deduction=leave_deduction,
            other_deductions=inp.other_deductions,
            total_deductions=total_deductions,
            net_pay=net_pay,
            breakdown=breakdown,
        )


# ---------------------------------------------------------------------------
# Celery task wiring (app/modules/payroll/tasks.py) — shown here for context
# on how the pure engine above gets invoked in production.
# ---------------------------------------------------------------------------
"""
from celery import shared_task, chord
from app.modules.payroll.engine import PayrollEngine, PayrollCalculationInput
from app.modules.payroll.integrations import attendance as attendance_svc
from app.modules.payroll.integrations import leave as leave_svc
from app.modules.payroll.integrations import loans as loan_svc
from app.modules.payroll import repository as payroll_repo

engine = PayrollEngine()

@shared_task(bind=True, max_retries=3, acks_late=True)
def calculate_employee_payroll(self, tenant_id: str, payroll_run_id: str, employee_id: str):
    with tenant_session(tenant_id) as db:
        run = payroll_repo.get_run(db, payroll_run_id)
        calc_input = build_calculation_input(db, employee_id, run.period_start, run.period_end)
        result = engine.calculate(calc_input)
        payroll_repo.upsert_run_item(db, payroll_run_id, employee_id, result)
        db.commit()

@shared_task
def finalize_payroll_summary(results, tenant_id: str, payroll_run_id: str):
    # chord callback: runs once every employee task completes
    with tenant_session(tenant_id) as db:
        payroll_repo.mark_run_calculated(db, payroll_run_id)
        db.commit()

def dispatch_payroll_run(tenant_id: str, payroll_run_id: str, employee_ids: list[str]):
    header = [calculate_employee_payroll.s(tenant_id, payroll_run_id, eid) for eid in employee_ids]
    chord(header)(finalize_payroll_summary.s(tenant_id, payroll_run_id))
"""


# ---------------------------------------------------------------------------
# Example usage / smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    result = PayrollEngine().calculate(
        PayrollCalculationInput(
            salary_structure=SalaryStructure(
                salary_type=SalaryType.MONTHLY,
                basic_salary=Decimal("40000"),
                hourly_rate=None,
                contract_amount=None,
                allowances={"hra": Decimal("8000"), "transport": Decimal("2000")},
                pf_applicable=True,
                pf_employee_pct=Decimal("8"),
                pf_employer_pct=Decimal("8"),
            ),
            attendance=AttendanceSummary(
                total_working_days=26,
                present_days=Decimal("24"),
                absent_days=Decimal("0"),
                late_minutes_total=90,
                hours_worked=Decimal("0"),
            ),
            leave=LeaveSummary(paid_leave_days=Decimal("2"), unpaid_leave_days=Decimal("0")),
            overtime=OvertimeInput(amount=Decimal("1500")),
            bonus=BonusInput(festival_bonus_amount=Decimal("40000")),
            loan=LoanDeductionInput(due_installment_amount=Decimal("3000")),
            tax_slabs=[
                TaxSlab(Decimal("0"), Decimal("350000"), Decimal("0")),
                TaxSlab(Decimal("350000"), Decimal("650000"), Decimal("5")),
                TaxSlab(Decimal("650000"), None, Decimal("10")),
            ],
            late_deduction_policy=LateDeductionPolicy(),
        )
    )
    print(result)
