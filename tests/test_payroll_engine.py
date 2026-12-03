from decimal import Decimal
import pytest

from app.modules.payroll.engine import (
    AttendanceSummary, BonusInput, LateDeductionPolicy, LeaveSummary,
    LoanDeductionInput, OvertimeInput, PayrollCalculationInput, PayrollEngine,
    SalaryStructure, SalaryType, TaxSlab, calculate_tax, calculate_late_deduction,
)


def make_input(**overrides):
    values = dict(
        salary_structure=SalaryStructure(
            salary_type=SalaryType.MONTHLY,
            basic_salary=Decimal("40000"),
            hourly_rate=None,
            contract_amount=None,
            allowances={"housing": Decimal("8000"), "transport": Decimal("2000")},
            pf_applicable=True,
            pf_employee_pct=Decimal("8"),
            pf_employer_pct=Decimal("8"),
        ),
        attendance=AttendanceSummary(
            total_working_days=26,
            present_days=Decimal("24"),
            absent_days=Decimal("0"),
            late_minutes_total=0,
            hours_worked=Decimal("0"),
        ),
        leave=LeaveSummary(paid_leave_days=Decimal("2"), unpaid_leave_days=Decimal("0")),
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
    values.update(overrides)
    return PayrollCalculationInput(**values)


def test_progressive_tax_applies_top_marginal_band():
    assert calculate_tax(Decimal("700000"), make_input().tax_slabs) == Decimal("20000.00")


def test_progressive_tax_does_not_tax_income_below_first_threshold():
    assert calculate_tax(Decimal("200000"), make_input().tax_slabs) == Decimal("0.00")


def test_monthly_payroll_calculates_gross_pf_and_net():
    result = PayrollEngine().calculate(make_input())
    assert result.basic_salary == Decimal("40000.00")
    assert result.allowances_total == Decimal("10000.00")
    assert result.gross_salary == Decimal("50000.00")
    assert result.pf_employee_amount == Decimal("3200.00")
    assert result.tax_amount == Decimal("881.67")
    assert result.net_pay == Decimal("45918.33")


def test_late_deduction_rounds_partial_units_up():
    policy = LateDeductionPolicy(
        grace_minutes_per_period=120,
        minutes_per_deduction_unit=60,
        deduction_per_unit_days=Decimal("0.5"),
        max_deduction_days=Decimal("3"),
    )
    assert calculate_late_deduction(121, Decimal("1000"), policy) == Decimal("500.00")


def test_net_pay_never_goes_negative_and_unrecovered_amount_is_reported():
    result = PayrollEngine().calculate(make_input(loan=LoanDeductionInput(due_installment_amount=Decimal("60000"))))
    assert result.net_pay == Decimal("0")
    assert result.breakdown["unrecovered_deductions"] == "14081.67"


def test_hourly_salary_requires_hourly_rate():
    structure = SalaryStructure(
        salary_type=SalaryType.HOURLY,
        basic_salary=Decimal("0"),
        hourly_rate=None,
        contract_amount=None,
        allowances={},
        pf_applicable=False,
        pf_employee_pct=Decimal("0"),
        pf_employer_pct=Decimal("0"),
    )
    with pytest.raises(ValueError, match="hourly_rate"):
        PayrollEngine().calculate(make_input(salary_structure=structure))


def test_invalid_working_day_count_is_rejected():
    attendance = AttendanceSummary(0, Decimal("0"), Decimal("0"), 0, Decimal("0"))
    with pytest.raises(ValueError, match="total_working_days"):
        PayrollEngine().calculate(make_input(attendance=attendance))


def test_progressive_tax_rejects_gaps_between_bands():
    slabs = [
        TaxSlab(Decimal("0"), Decimal("350000"), Decimal("0")),
        TaxSlab(Decimal("400000"), None, Decimal("10")),
    ]
    with pytest.raises(ValueError, match="contiguous"):
        calculate_tax(Decimal("500000"), slabs)


def test_progressive_tax_requires_open_ended_final_band():
    slabs = [
        TaxSlab(Decimal("0"), Decimal("350000"), Decimal("0")),
        TaxSlab(Decimal("350000"), Decimal("650000"), Decimal("5")),
    ]
    with pytest.raises(ValueError, match="final tax slab"):
        calculate_tax(Decimal("700000"), slabs)


def test_progressive_tax_requires_first_band_to_start_at_zero():
    slabs = [TaxSlab(Decimal("100000"), None, Decimal("10"))]
    with pytest.raises(ValueError, match="start at zero"):
        calculate_tax(Decimal("500000"), slabs)
