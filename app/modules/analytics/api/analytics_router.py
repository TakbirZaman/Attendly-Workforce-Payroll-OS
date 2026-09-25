"""Analytics — reads only from materialized views (never live OLTP for heavy aggs)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import CurrentUser, get_current_user, require_roles

router = APIRouter(prefix="/api/v1/analytics", tags=["Analytics"])


@router.get("/attendance-trends", dependencies=[Depends(require_roles("company_admin", "hr_manager"))])
async def attendance_trends(
    branch_id: str | None = Query(None),
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    session: AsyncSession = Depends(get_db_session),
    user: CurrentUser = Depends(get_current_user),
):
    # Production: SELECT * FROM mv_attendance_daily_summary WHERE ...
    # Fallback: return empty series if materialized view not yet created
    try:
        rows = (await session.execute(text("SELECT * FROM mv_attendance_daily_summary LIMIT 30"))).mappings().all()
        return {"data": [dict(r) for r in rows]}
    except Exception:
        return {"data": [], "meta": {"source": "materialized_view_not_ready"}}


@router.get("/payroll-cost-trends", dependencies=[Depends(require_roles("company_admin", "hr_manager", "finance_manager"))])
async def payroll_cost_trends(
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    session: AsyncSession = Depends(get_db_session),
    user: CurrentUser = Depends(get_current_user),
):
    try:
        rows = (await session.execute(text("SELECT * FROM mv_payroll_cost_monthly LIMIT 12"))).mappings().all()
        return {"data": [dict(r) for r in rows]}
    except Exception:
        return {"data": [], "meta": {"source": "materialized_view_not_ready"}}


@router.get("/department-analysis", dependencies=[Depends(require_roles("company_admin", "hr_manager"))])
async def department_analysis(session: AsyncSession = Depends(get_db_session), user: CurrentUser = Depends(get_current_user)):
    try:
        rows = (await session.execute(text("SELECT * FROM mv_department_headcount"))).mappings().all()
        return {"data": [dict(r) for r in rows]}
    except Exception:
        return {"data": [], "meta": {"source": "materialized_view_not_ready"}}
