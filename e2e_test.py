"""End-to-end test with real Postgres (password admin123)"""
import asyncio
import sys
import os
import selectors
# Fix Windows Proactor issue for psycopg async
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    loop = asyncio.SelectorEventLoop(selectors.SelectSelector())
    asyncio.set_event_loop(loop)

sys.path.insert(0, r"C:\Users\Takbir Zaman\Downloads\new work\merged")

import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.database import get_engine, Base
from app.modules.company.models.company import Company
from app.modules.employee.models.employee import Employee
from app.modules.leave.models.leave import LeaveType, AccrualFrequency, LeaveApplicationStatus, LeaveDurationType
from app.modules.leave.repository.leave_repository import LeaveRepository
from app.modules.leave.service.leave_service import LeaveService
from app.modules.leave.ports import DefaultEmployeeDirectoryAdapter

# Helper to find working days window
def find_working_window(days=3):
    start = date.today() + timedelta(days=1)
    while True:
        count = sum(1 for i in range(days) if (start + timedelta(days=i)).weekday() not in (4,5))
        if count == days:
            return start, start + timedelta(days=days-1)
        start += timedelta(days=1)

async def main():
    engine = get_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    
    async with factory() as session:
        # Clean previous test data (order matters due to FK)
        for tbl in ["leave_approval_steps", "leave_applications", "leave_balances", "leave_policy_approvers", "leave_types", "employees", "companies"]:
            await session.execute(select(1).select_from(Base.metadata.tables[tbl]) if False else __import__('sqlalchemy', fromlist=['text']).text(f"DELETE FROM {tbl}"))
        await session.commit()
        
        # Create company
        company = Company(id=uuid.uuid4(), name="Acme Corp", slug="acme-test")
        session.add(company)
        await session.flush()
        print(f"Company: {company.id} {company.slug}")

        # Create employees: employee, manager, hr
        emp_id = uuid.uuid4()
        mgr_id = uuid.uuid4()
        hr_id = uuid.uuid4()
        emp = Employee(id=emp_id, company_id=company.id, gender="male", role="employee", is_active=True)
        mgr = Employee(id=mgr_id, company_id=company.id, gender="male", role="hr_manager", is_active=True)
        hr = Employee(id=hr_id, company_id=company.id, gender="female", role="company_admin", is_active=True)
        # Set reporting manager
        emp.reporting_manager_id = mgr_id
        session.add_all([emp, mgr, hr])
        await session.flush()
        print(f"Employees: emp={emp_id} mgr={mgr_id} hr={hr_id}")

        # Seed leave types via service
        repo = LeaveRepository(session)
        service = LeaveService(repo=repo, employee_port=DefaultEmployeeDirectoryAdapter(session))
        types = await service.seed_default_leave_types(company.id)
        await session.flush()
        print(f"Seeded types: {[t.code for t in types]}")
        assert sorted(t.code for t in types) == ["CL", "EL", "ML", "SL", "UL"]
        # Verify enum stored lowercase
        cl = next(t for t in types if t.code == "CL")
        print(f"CL accrual_frequency: {cl.accrual_frequency} value={cl.accrual_frequency.value} expected yearly")
        assert cl.accrual_frequency.value == "yearly", f"Enum bug: got {cl.accrual_frequency}"
        # Verify max_consecutive_days
        assert cl.max_consecutive_days == 3
        print("Enum and max_consecutive_days OK")

        # Create approval chain: level1 reporting_manager, level2 company_admin
        from app.modules.leave.models.leave import LeavePolicyApprover
        chain1 = LeavePolicyApprover(company_id=company.id, leave_type_id=None, level=1, approver_role="reporting_manager")
        chain2 = LeavePolicyApprover(company_id=company.id, leave_type_id=None, level=2, approver_role="company_admin")
        session.add_all([chain1, chain2])
        await session.flush()
        print("Approval chain created: 1->reporting_manager, 2->company_admin")

        # Initialize balances for employee
        balances = await service.initialize_yearly_balances(company.id, emp_id, date.today().year)
        await session.flush()
        print(f"Balances initialized: {len(balances)} rows")
        # Give CL balance some available days
        cl_balance = next(b for b in balances if b.leave_type_id == cl.id)
        cl_balance.available_days = Decimal("10")
        cl_balance.accrued_days = Decimal("10")
        await session.flush()
        print(f"CL balance set to 10 available")

        # Find working window
        start, end = find_working_window(2)
        print(f"Requesting leave {start} to {end} (2 working days)")

        # Apply for leave
        app = await service.apply_for_leave(
            company_id=company.id,
            employee_id=emp_id,
            employee_branch_id=None,
            employee_gender="male",
            leave_type_id=cl.id,
            start_date=start,
            end_date=end,
            duration_type=LeaveDurationType.FULL_DAY,
            reason="Family event",
            document_url=None,
        )
        await session.flush()
        print(f"Application created: {app.id} status={app.status} total_days={app.total_days} steps={len(app.approval_steps)}")
        assert app.status == LeaveApplicationStatus.PENDING
        assert len(app.approval_steps) == 2
        assert app.approval_steps[0].approver_id == mgr_id
        assert app.approval_steps[1].approver_id == hr_id
        print("Application + approval_steps OK - bug #4 fixed (no MissingGreenlet)")

        # Manager approves level 1
        app = await service.decide_step(company.id, app.id, mgr_id, approve=True, comment="ok")
        await session.flush()
        print(f"After mgr approve: status={app.status} level={app.current_approval_level}")
        assert app.current_approval_level == 2
        assert app.status == LeaveApplicationStatus.PENDING

        # HR approves level 2 (final)
        app = await service.decide_step(company.id, app.id, hr_id, approve=True, comment="approved")
        await session.flush()
        print(f"After hr approve: status={app.status} decided_at={app.decided_at}")
        assert app.status == LeaveApplicationStatus.APPROVED

        # Check balance debited
        updated_bal = await repo.get_balance(company.id, emp_id, cl.id, date.today().year)
        print(f"Balance after approval: available={updated_bal.available_days} used={updated_bal.used_days}")
        assert updated_bal.available_days == Decimal("8")
        assert updated_bal.used_days == Decimal("2")
        print("Balance debit OK")

        # Test half-day on weekend rejected
        from app.modules.leave.exceptions import InvalidHalfDayRequest
        friday = date(2026, 9, 11)  # Friday = weekend
        try:
            await service.calculate_working_days(company.id, None, friday, friday, LeaveDurationType.FIRST_HALF)
            print("FAIL half-day weekend not rejected")
            sys.exit(1)
        except InvalidHalfDayRequest:
            print("Half-day weekend correctly rejected")

        # Test max consecutive days - use window far beyond existing app to avoid overlap
        from app.modules.leave.exceptions import ExceedsMaxConsecutiveDays
        long_start = end + timedelta(days=20)
        # ensure long_start is working window
        while long_start.weekday() in (4,5):
            long_start += timedelta(days=1)
        long_end = long_start + timedelta(days=10)  # will be >3 working days
        try:
            await service.apply_for_leave(
                company_id=company.id, employee_id=emp_id, employee_branch_id=None,
                employee_gender="male", leave_type_id=cl.id,
                start_date=long_start, end_date=long_end,
                duration_type=LeaveDurationType.FULL_DAY, reason="too long", document_url=None
            )
            print("FAIL max consecutive not enforced")
            sys.exit(1)
        except ExceedsMaxConsecutiveDays:
            print("Max consecutive days correctly enforced")

        await session.commit()
        print("\n=== ALL E2E CHECKS PASSED ===")

if __name__ == "__main__":
    asyncio.run(main())
