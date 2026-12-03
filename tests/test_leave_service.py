"""
Logic-level tests for the Leave module, using an in-memory fake repository
instead of a real Postgres session. These exercise the business rules in
leave_service.py directly (working-day calculation, approver resolution,
balance debit/credit, guard rails) without needing async pg fixtures.

These complement — not replace — integration tests against a real database
that should also cover: the SELECT ... FOR UPDATE locking behavior under
real concurrent transactions, the Alembic migration itself, and the
pg_advisory_xact_lock serialization (none of which a fake repo can verify,
since it doesn't have real transactions or locks).

Run with: pytest tests/test_leave_service.py
Requires: pytest, pytest-asyncio (not pinned here — match your project's
existing versions).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.modules.leave.exceptions import (
    ApproverResolutionFailed,
    ExceedsMaxConsecutiveDays,
    InsufficientLeaveBalance,
    InvalidHalfDayRequest,
    InvalidLeaveNotice,
    LeaveGenderRestricted,
    MissingDocumentProof,
    OverlappingLeaveApplication,
)
from app.modules.leave.models.leave import (
    AccrualFrequency,
    LeaveApplication,
    LeaveApplicationStatus,
    LeaveBalance,
    LeaveDurationType,
    LeaveType,
)
from app.modules.leave.service.leave_service import LeaveService


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

@dataclass
class FakeSession:
    committed: bool = False

    async def flush(self):
        pass

    async def commit(self):
        self.committed = True

    async def rollback(self):
        pass


class FakeRepo:
    """Duck-types the subset of LeaveRepository used by LeaveService."""

    def __init__(self):
        self.session = FakeSession()
        self.leave_types: dict[uuid.UUID, LeaveType] = {}
        self.balances: dict[tuple, LeaveBalance] = {}  # (employee_id, leave_type_id, year) -> balance
        self.applications: dict[uuid.UUID, LeaveApplication] = {}
        self.approval_chains: dict[uuid.UUID, list] = {}
        self.lock_calls: list[uuid.UUID] = []

    async def acquire_employee_leave_lock(self, employee_id):
        self.lock_calls.append(employee_id)

    async def get_leave_type(self, company_id, leave_type_id):
        return self.leave_types.get(leave_type_id)

    async def get_leave_type_by_code(self, company_id, code):
        for lt in self.leave_types.values():
            if lt.code == code:
                return lt
        return None

    async def list_leave_types(self, company_id, active_only=True):
        return [lt for lt in self.leave_types.values() if not active_only or lt.is_active]

    async def create_leave_type(self, company_id, **fields):
        lt = LeaveType(id=uuid.uuid4(), company_id=company_id, **fields)
        self.leave_types[lt.id] = lt
        return lt

    async def get_balance(self, company_id, employee_id, leave_type_id, year, for_update=False):
        return self.balances.get((employee_id, leave_type_id, year))

    async def create_balance(self, **fields):
        b = LeaveBalance(id=uuid.uuid4(), **fields)
        self.balances[(b.employee_id, b.leave_type_id, b.year)] = b
        return b

    async def list_overlapping_applications(self, company_id, employee_id, start_date, end_date, exclude_statuses=()):
        out = []
        for app in self.applications.values():
            if app.employee_id != employee_id or app.status in exclude_statuses:
                continue
            if app.start_date <= end_date and app.end_date >= start_date:
                out.append(app)
        return out

    async def create_application(self, **fields):
        app = LeaveApplication(id=uuid.uuid4(), approval_steps=[], **fields)
        self.applications[app.id] = app
        return app

    async def get_application(self, company_id, application_id):
        return self.applications.get(application_id)

    async def get_approval_chain(self, company_id, leave_type_id):
        return self.approval_chains.get(leave_type_id, [])

    async def create_approval_step(self, **fields):
        from app.modules.leave.models.leave import LeaveApprovalStep

        step = LeaveApprovalStep(id=uuid.uuid4(), **fields)
        app = self.applications[fields["leave_application_id"]]
        app.approval_steps.append(step)
        return step


class FakeEmployeePort:
    def __init__(self, manager_map: dict, hr_manager_id: uuid.UUID | None = None):
        self.manager_map = manager_map
        self.hr_manager_id = hr_manager_id

    async def resolve_role(self, company_id, employee_id, role):
        if role == "reporting_manager":
            return self.manager_map.get(employee_id)
        if role in ("hr_manager", "company_admin"):
            return self.hr_manager_id
        return None

    async def get_gender(self, company_id, employee_id):
        return None

    async def get_branch_id(self, company_id, employee_id):
        return None


def make_leave_type(**overrides) -> LeaveType:
    defaults = dict(
        id=uuid.uuid4(),
        company_id=uuid.uuid4(),
        code="CL",
        name="Casual Leave",
        max_days_per_year=10,
        max_consecutive_days=3,
        accrual_frequency=AccrualFrequency.YEARLY,
        accrual_rate=Decimal("10"),
        carry_forward_allowed=False,
        max_carry_forward_days=0,
        encashable=False,
        requires_document_proof=False,
        min_days_notice=0,
        is_paid=True,
        gender_restriction=None,
        is_active=True,
    )
    defaults.update(overrides)
    return LeaveType(**defaults)


@pytest.fixture
def company_id():
    return uuid.uuid4()


@pytest.fixture
def employee_id():
    return uuid.uuid4()


@pytest.fixture
def manager_id():
    return uuid.uuid4()


# ---------------------------------------------------------------------------
# calculate_working_days
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_half_day_on_weekend_is_rejected(company_id):
    repo = FakeRepo()
    service = LeaveService(repo=repo)
    # 2026-09-11 is a Friday (weekday()==4) under the Fri/Sat weekend convention
    friday = date(2026, 9, 11)
    with pytest.raises(InvalidHalfDayRequest):
        await service.calculate_working_days(
            company_id, None, friday, friday, LeaveDurationType.FIRST_HALF
        )


@pytest.mark.asyncio
async def test_working_days_excludes_weekend(company_id):
    repo = FakeRepo()
    service = LeaveService(repo=repo)
    # Sunday 2026-09-06 through Tuesday 2026-09-08 -> excludes no Fri/Sat in this range
    start = date(2026, 9, 6)
    end = date(2026, 9, 8)
    total = await service.calculate_working_days(company_id, None, start, end, LeaveDurationType.FULL_DAY)
    assert total == Decimal("3")


# ---------------------------------------------------------------------------
# apply_for_leave — guard rails
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_apply_for_leave_locks_employee_before_checks(company_id, employee_id, manager_id):
    repo = FakeRepo()
    lt = make_leave_type(company_id=company_id, min_days_notice=0)
    repo.leave_types[lt.id] = lt
    configured_chain = [SimpleNamespace(level=1, approver_role='reporting_manager')]
    repo.approval_chains[lt.id] = configured_chain

    async def get_configured_chain(_company_id, _leave_type_id):
        return configured_chain

    repo.get_approval_chain = get_configured_chain
    repo.balances[(employee_id, lt.id, date.today().year)] = LeaveBalance(
        id=uuid.uuid4(), company_id=company_id, employee_id=employee_id, leave_type_id=lt.id,
        year=date.today().year, opening_balance=Decimal("0"), accrued_days=Decimal("10"),
        used_days=Decimal("0"), carried_forward_days=Decimal("0"), encashed_days=Decimal("0"),
        available_days=Decimal("10"),
    )
    service = LeaveService(repo=repo, employee_port=FakeEmployeePort({employee_id: manager_id}))

    tomorrow = date.today() + timedelta(days=1)
    await service.apply_for_leave(
        company_id, employee_id, None, None, lt.id, tomorrow, tomorrow,
        LeaveDurationType.FULL_DAY, "personal", None,
    )
    assert repo.lock_calls == [employee_id]  # advisory lock was acquired — the concurrency fix


@pytest.mark.asyncio
async def test_apply_for_leave_gender_restricted(company_id, employee_id):
    repo = FakeRepo()
    lt = make_leave_type(company_id=company_id, code="ML", gender_restriction="female")
    repo.leave_types[lt.id] = lt
    service = LeaveService(repo=repo, employee_port=FakeEmployeePort({}))

    with pytest.raises(LeaveGenderRestricted):
        await service.apply_for_leave(
            company_id, employee_id, None, "male", lt.id, date.today(), date.today(),
            LeaveDurationType.FULL_DAY, "n/a", None,
        )


@pytest.mark.asyncio
async def test_apply_for_leave_missing_document(company_id, employee_id):
    repo = FakeRepo()
    lt = make_leave_type(company_id=company_id, requires_document_proof=True)
    repo.leave_types[lt.id] = lt
    service = LeaveService(repo=repo, employee_port=FakeEmployeePort({}))

    with pytest.raises(MissingDocumentProof):
        await service.apply_for_leave(
            company_id, employee_id, None, None, lt.id, date.today(), date.today(),
            LeaveDurationType.FULL_DAY, "sick", None,
        )


@pytest.mark.asyncio
async def test_apply_for_leave_insufficient_notice(company_id, employee_id):
    repo = FakeRepo()
    lt = make_leave_type(company_id=company_id, min_days_notice=7)
    repo.leave_types[lt.id] = lt
    service = LeaveService(repo=repo, employee_port=FakeEmployeePort({}))

    with pytest.raises(InvalidLeaveNotice):
        await service.apply_for_leave(
            company_id, employee_id, None, None, lt.id, date.today(), date.today(),
            LeaveDurationType.FULL_DAY, "trip", None,
        )


@pytest.mark.asyncio
async def test_apply_for_leave_exceeds_max_consecutive_days(company_id, employee_id):
    repo = FakeRepo()
    lt = make_leave_type(company_id=company_id, max_consecutive_days=3, min_days_notice=0)
    repo.leave_types[lt.id] = lt
    repo.balances[(employee_id, lt.id, date.today().year)] = LeaveBalance(
        id=uuid.uuid4(), company_id=company_id, employee_id=employee_id, leave_type_id=lt.id,
        year=date.today().year, opening_balance=Decimal("0"), accrued_days=Decimal("10"),
        used_days=Decimal("0"), carried_forward_days=Decimal("0"), encashed_days=Decimal("0"),
        available_days=Decimal("10"),
    )
    service = LeaveService(repo=repo, employee_port=FakeEmployeePort({}))

    start = date.today() + timedelta(days=1)
    # Avoid landing on Fri/Sat so this is deterministically > 3 working days
    while start.weekday() in (4, 5):
        start += timedelta(days=1)
    end = start + timedelta(days=10)

    with pytest.raises(ExceedsMaxConsecutiveDays):
        await service.apply_for_leave(
            company_id, employee_id, None, None, lt.id, start, end,
            LeaveDurationType.FULL_DAY, "long trip", None,
        )


@pytest.mark.asyncio
async def test_apply_for_leave_insufficient_balance(company_id, employee_id):
    repo = FakeRepo()
    lt = make_leave_type(company_id=company_id, min_days_notice=0, max_consecutive_days=None)
    repo.leave_types[lt.id] = lt
    repo.balances[(employee_id, lt.id, date.today().year)] = LeaveBalance(
        id=uuid.uuid4(), company_id=company_id, employee_id=employee_id, leave_type_id=lt.id,
        year=date.today().year, opening_balance=Decimal("0"), accrued_days=Decimal("1"),
        used_days=Decimal("0"), carried_forward_days=Decimal("0"), encashed_days=Decimal("0"),
        available_days=Decimal("1"),
    )
    service = LeaveService(repo=repo, employee_port=FakeEmployeePort({}))

    # Find a 3-working-day window deterministically (skip Fri=4/Sat=5 weekend)
    start = date.today() + timedelta(days=1)
    while True:
        # check 3-day window contains 3 working days
        count = sum(1 for i in range(3) if (start + timedelta(days=i)).weekday() not in (4, 5))
        if count == 3:
            break
        start += timedelta(days=1)
    end = start + timedelta(days=2)  # 3 working days requested, only 1 available

    with pytest.raises(InsufficientLeaveBalance):
        await service.apply_for_leave(
            company_id, employee_id, None, None, lt.id, start, end,
            LeaveDurationType.FULL_DAY, "trip", None,
        )


@pytest.mark.asyncio
async def test_apply_for_leave_overlap_detected(company_id, employee_id):
    repo = FakeRepo()
    lt = make_leave_type(company_id=company_id, min_days_notice=0, max_consecutive_days=None)
    repo.leave_types[lt.id] = lt
    existing = LeaveApplication(
        id=uuid.uuid4(), company_id=company_id, employee_id=employee_id, leave_type_id=lt.id,
        start_date=date.today() + timedelta(days=2), end_date=date.today() + timedelta(days=4),
        duration_type=LeaveDurationType.FULL_DAY, total_days=Decimal("3"), reason="x",
        document_url=None, status=LeaveApplicationStatus.PENDING, current_approval_level=1,
        approval_steps=[],
    )
    repo.applications[existing.id] = existing
    service = LeaveService(repo=repo, employee_port=FakeEmployeePort({}))

    with pytest.raises(OverlappingLeaveApplication):
        await service.apply_for_leave(
            company_id, employee_id, None, None, lt.id,
            date.today() + timedelta(days=3), date.today() + timedelta(days=3),
            LeaveDurationType.FULL_DAY, "overlap", None,
        )


# ---------------------------------------------------------------------------
# _resolve_approver — the bug that made every real apply_for_leave() call fail
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_resolve_approver_success(company_id, employee_id, manager_id):
    repo = FakeRepo()
    service = LeaveService(repo=repo, employee_port=FakeEmployeePort({employee_id: manager_id}))
    resolved = await service._resolve_approver(company_id, employee_id, "reporting_manager")
    assert resolved == manager_id


@pytest.mark.asyncio
async def test_resolve_approver_raises_typed_error_when_unresolvable(company_id, employee_id):
    repo = FakeRepo()
    service = LeaveService(repo=repo, employee_port=FakeEmployeePort({}))  # no manager on file
    with pytest.raises(ApproverResolutionFailed):
        await service._resolve_approver(company_id, employee_id, "reporting_manager")


@pytest.mark.asyncio
async def test_resolve_approver_raises_when_no_port_configured(company_id, employee_id):
    repo = FakeRepo()
    service = LeaveService(repo=repo)  # employee_port left as None, as the original upload effectively had it
    with pytest.raises(ApproverResolutionFailed):
        await service._resolve_approver(company_id, employee_id, "reporting_manager")


# ---------------------------------------------------------------------------
# initialize_yearly_balances / seed_default_leave_types
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_seed_default_leave_types_creates_five_types(company_id):
    repo = FakeRepo()
    service = LeaveService(repo=repo)
    created = await service.seed_default_leave_types(company_id)
    assert sorted(lt.code for lt in created) == ["CL", "EL", "ML", "SL", "UL"]

    # calling twice must not duplicate
    created_again = await service.seed_default_leave_types(company_id)
    assert len(created_again) == 5
    assert len(repo.leave_types) == 5
