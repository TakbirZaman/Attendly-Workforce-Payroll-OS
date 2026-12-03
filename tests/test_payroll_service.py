from datetime import date
from decimal import Decimal

from app.modules.payroll.service.payroll_service import prorated_leave_days, working_days_between


def test_working_days_excludes_friday_and_saturday():
    assert working_days_between(date(2026, 12, 3), date(2026, 12, 9)) == 5


def test_prorated_leave_days_returns_full_days_inside_pay_period():
    assert prorated_leave_days(
        date(2026, 12, 7), date(2026, 12, 8), Decimal("2"),
        date(2026, 12, 1), date(2026, 12, 31),
    ) == Decimal("2")


def test_prorated_leave_days_handles_partial_overlap():
    assert prorated_leave_days(
        date(2026, 11, 30), date(2026, 12, 2), Decimal("3"),
        date(2026, 12, 1), date(2026, 12, 31),
    ) == Decimal("2")


def test_prorated_leave_days_returns_zero_for_non_overlapping_period():
    assert prorated_leave_days(
        date(2026, 11, 1), date(2026, 11, 3), Decimal("3"),
        date(2026, 12, 1), date(2026, 12, 31),
    ) == Decimal("0")
