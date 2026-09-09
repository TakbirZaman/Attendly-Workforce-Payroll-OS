"""API integration test via FastAPI TestClient + real DB"""
import asyncio, selectors, sys, uuid, os
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

sys.path.insert(0, r"C:\Users\Takbir Zaman\Downloads\new work\merged")
from datetime import date, timedelta
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.core.database import get_engine
from sqlalchemy.ext.asyncio import async_sessionmaker
from app.modules.company.models.company import Company
from app.modules.employee.models.employee import Employee
from app.modules.leave.models.leave import LeaveType
from app.core.security import CurrentUser, get_current_user
from app.core.database import get_db_session

async def setup():
    engine = get_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        # clean
        for tbl in ["leave_approval_steps", "leave_applications", "leave_balances", "leave_policy_approvers", "leave_types", "employees", "companies"]:
            await session.execute(__import__('sqlalchemy', fromlist=['text']).text(f"DELETE FROM {tbl}"))
        await session.commit()
        company_id = uuid.uuid4()
        emp_id = uuid.uuid4()
        mgr_id = uuid.uuid4()
        company = Company(id=company_id, name="Api Test Co", slug="api-test")
        emp = Employee(id=emp_id, company_id=company_id, gender="male", role="employee", is_active=True)
        mgr = Employee(id=mgr_id, company_id=company_id, gender="male", role="hr_manager", is_active=True)
        emp.reporting_manager_id = mgr_id
        session.add_all([company, emp, mgr])
        await session.flush()
        # approval chain
        from app.modules.leave.models.leave import LeavePolicyApprover
        session.add(LeavePolicyApprover(company_id=company_id, leave_type_id=None, level=1, approver_role="reporting_manager"))
        await session.commit()
        return company_id, emp_id, mgr_id

def find_window():
    start = date.today() + timedelta(days=1)
    while start.weekday() in (4,5):
        start += timedelta(days=1)
    # find 2 working days
    while True:
        cnt = sum(1 for i in range(2) if (start + timedelta(days=i)).weekday() not in (4,5))
        if cnt==2:
            return start, start+timedelta(days=1)
        start+=timedelta(days=1)

async def main():
    company_id, emp_id, mgr_id = await setup()
    print(f"Setup: company={company_id} emp={emp_id} mgr={mgr_id}")

    # override auth for employee
    fake_user = CurrentUser(company_id=company_id, employee_id=emp_id, branch_id=None, gender="male")
    # Need to override both get_current_user and get_db_session? get_db_session needs real DB
    # We'll keep get_db_session real (uses engine), only override get_current_user
    app.dependency_overrides[get_current_user] = lambda: fake_user

    # Need to also mock require_roles for seed - create admin user override for seeding
    from app.core.security import require_roles
    # The seed endpoint requires company_admin role - our fake_user has no roles check? require_roles just returns True stub, so ok

    client = TestClient(app)
    
    # Seed types as emp (our stub require_roles always passes)
    resp = client.post("/api/v1/leave/types/seed-defaults")
    print("seed:", resp.status_code, resp.json()[:1] if resp.status_code==200 else resp.text[:500])
    assert resp.status_code == 200, resp.text
    types = resp.json()
    cl = next(t for t in types if t["code"]=="CL")
    print(f"CL type: {cl['code']} accrual={cl['accrual_frequency']} max_consec={cl['max_consecutive_days']}")
    assert cl["accrual_frequency"] == "yearly"
    assert cl["max_consecutive_days"] == 3

    # Need to create balance for emp - do via direct DB since no API for it
    from app.core.database import get_engine
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.modules.leave.models.leave import LeaveBalance
    from decimal import Decimal
    engine = get_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        bal = LeaveBalance(company_id=company_id, employee_id=emp_id, leave_type_id=uuid.UUID(cl["id"]), year=date.today().year, opening_balance=Decimal("0"), accrued_days=Decimal("10"), used_days=Decimal("0"), carried_forward_days=Decimal("0"), encashed_days=Decimal("0"), available_days=Decimal("10"))
        session.add(bal)
        await session.commit()
        print("Balance created 10 days")

    # Test list types
    resp = client.get("/api/v1/leave/types")
    print("list types:", resp.status_code, len(resp.json()))
    assert resp.status_code == 200

    # Test balances me
    resp = client.get("/api/v1/leave/balances/me")
    print("balances me:", resp.status_code, resp.json())
    assert resp.status_code == 200
    assert any(b["available_days"]=="10.00" for b in resp.json())

    # Test invalid status filter -> 422
    resp = client.get("/api/v1/leave/applications/me?status=invalid")
    print("invalid status filter:", resp.status_code, resp.json())
    assert resp.status_code == 422

    # Apply for leave
    start, end = find_window()
    payload = {"leave_type_id": cl["id"], "start_date": str(start), "end_date": str(end), "duration_type": "full_day", "reason": "API test leave"}
    resp = client.post("/api/v1/leave/applications", json=payload)
    print("apply:", resp.status_code, resp.json() if resp.status_code!=201 else f"OK id={resp.json()['id']} steps={len(resp.json()['approval_steps'])}")
    assert resp.status_code == 201, resp.text
    app_id = resp.json()["id"]
    assert len(resp.json()["approval_steps"]) == 1
    print("Apply OK - bug #4 fixed via API")

    # Manager approves
    mgr_user = CurrentUser(company_id=company_id, employee_id=mgr_id, branch_id=None, gender="male")
    app.dependency_overrides[get_current_user] = lambda: mgr_user
    # Need to re-create client to pick up override? TestClient uses same app
    resp = client.post(f"/api/v1/leave/applications/{app_id}/decision", json={"approve": True, "comment": "ok"})
    print("manager approve:", resp.status_code, resp.json().get("status") if resp.status_code==200 else resp.text[:500])
    assert resp.status_code == 200
    assert resp.json()["status"] == "approved"
    print("Manager approve OK - full workflow works")

    # Check balance debited via API
    app.dependency_overrides[get_current_user] = lambda: fake_user
    resp = client.get("/api/v1/leave/balances/me")
    print("balances after:", resp.json())
    # Should be 8.00 now (10 - 2)
    bal = next(b for b in resp.json() if b["leave_type_code"]=="CL")
    print(f"CL balance after approval: {bal['available_days']} expected 8.00")
    assert bal["available_days"] == "8.00"

    print("\n=== API E2E ALL PASSED ===")

if __name__ == "__main__":
    asyncio.run(main())
