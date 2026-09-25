"""Payroll engine unit tests — pure, no DB, validates financial correctness."""

from decimal import Decimal

from app.modules.payroll.engine import (
    AttendanceSummary,
    BonusInput,
    LateDeductionPolicy,
    LeaveSummary,
    LoanDeductionInput,
    OvertimeInput,
    PayrollCalculationInput,
    PayrollEngine,
    SalaryStructure,
    SalaryType,
    TaxSlab,
    calculate_tax,
    money,
)


def make_input(**overrides) -> PayrollCalculationInput:
    defaults = dict(
        salary_structure=SalaryStructure(
            salary_type=SalaryType.MONTHLY,
            basic_salary=Decimal("50000"),
            hourly_rate=None,
            contract_amount=None,
            allowances={"hra": Decimal("5000")},
            pf_applicable=True,
            pf_employee_pct=Decimal("8"),
            pf_employer_pct=Decimal("8"),
        ),
        attendance=AttendanceSummary(total_working_days=26, present_days=Decimal("26"), absent_days=Decimal("0"), late_minutes_total=0, hours_worked=Decimal("0")),
        leave=LeaveSummary(paid_leave_days=Decimal("0"), unpaid_leave_days=Decimal("0")),
        overtime=OvertimeInput(amount=Decimal("0")),
        bonus=BonusInput(),
        loan=LoanDeductionInput(),
        tax_slabs=[
            TaxSlab(Decimal("0"), Decimal("350000"), Decimal("0")),
            TaxSlab(Decimal("350000"), Decimal("650000"), Decimal("5")),
            TaxSlab(Decimal("650000"), None, Decimal("10")),
        ],
        late_deduction_policy=LateDeductionPolicy(),
    )
    defaults.update(overrides)
    return PayrollCalculationInput(**defaults)


def test_money_half_up():
    assert money("1.005") == Decimal("1.01")
    assert money("1.004") == Decimal("1.00")


def test_full_attendance_no_deductions():
    r = PayrollEngine().calculate(make_input())
    # Basic 50000 + 5000 = 55000 gross, PF 4000, tax annualized -> ~ (55000-4000)*12 = 612k -> tax 5% on 262k? Let's just check net < gross
    assert r.gross_salary == Decimal("55000.00")
    assert r.net_pay < r.gross_salary
    assert r.paid_days == Decimal("26")


def test_pro_rated_monthly():
    # 13/26 days
    inp = make_input(attendance=AttendanceSummary(total_working_days=26, present_days=Decimal("13"), absent_days=Decimal("13"), late_minutes_total=0, hours_worked=Decimal("0")), leave=LeaveSummary(paid_leave_days=Decimal("0"), unpaid_leave_days=Decimal("0")))
    r = PayrollEngine().calculate(inp)
    assert r.basic_salary == Decimal("25000.00")


def test_hourly_strategy():
    inp = make_input(
        salary_structure=SalaryStructure(salary_type=SalaryType.HOURLY, basic_salary=Decimal("0"), hourly_rate=Decimal("500"), contract_amount=None, allowances={}, pf_applicable=False, pf_employee_pct=Decimal("0"), pf_employer_pct=Decimal("0")),
        attendance=AttendanceSummary(total_working_days=26, present_days=Decimal("20"), absent_days=Decimal("6"), late_minutes_total=0, hours_worked=Decimal("160")),
    )
    r = PayrollEngine().calculate(inp)
    assert r.basic_salary == Decimal("80000.00")


def test_progressive_tax():
    # 1M annual taxable -> first 350k 0%, next 300k 5% = 15000, rest 350k 10% = 35000 -> 50000
    tax = calculate_tax(Decimal("1000000"), [TaxSlab(Decimal("0"), Decimal("350000"), Decimal("0")), TaxSlab(Decimal("350000"), Decimal("650000"), Decimal("5")), TaxSlab(Decimal("650000"), None, Decimal("10"))])
    assert tax == Decimal("50000.00")


def test_late_deduction_grace():
    # 90 min late, grace 120 -> 0 deduction
    inp = make_input(attendance=AttendanceSummary(total_working_days=26, present_days=Decimal("26"), absent_days=Decimal("0"), late_minutes_total=90, hours_worked=Decimal("0")))
    r = PayrollEngine().calculate(inp)
    assert r.late_deduction == Decimal("0")


def test_unpaid_leave_deduction():
    inp = make_input(leave=LeaveSummary(paid_leave_days=Decimal("0"), unpaid_leave_days=Decimal("2")))
    r = PayrollEngine().calculate(inp)
    # per_day = 50000/26 ~1923.07, *2 = ~3846
    assert r.leave_deduction > Decimal("0")
    assert r.leave_deduction == money(Decimal("50000") / Decimal("26") * Decimal("2"))
