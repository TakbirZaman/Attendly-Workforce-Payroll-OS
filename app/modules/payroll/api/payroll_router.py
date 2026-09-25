from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import CurrentUser, get_current_user, require_roles
from app.core.pagination import PaginatedResponse, pagination_params, PaginationParams
from app.modules.payroll.exceptions import PayrollDomainError
from app.modules.payroll.models.payroll import PayrollRunStatus
from app.modules.payroll.repository.payroll_repository import PayrollRepository
from app.modules.payroll.schemas.payroll import (
    BonusCreate,
    PayrollRunCreate,
    PayrollRunOut,
    PayrollRunItemOut,
    SalaryStructureCreate,
    SalaryStructureOut,
)
from app.modules.payroll.service.payroll_service import PayrollService

router = APIRouter(prefix="/api/v1/payroll", tags=["Payroll"])


def get_payroll_service(session: AsyncSession = Depends(get_db_session)) -> PayrollService:
    return PayrollService(repo=PayrollRepository(session))


def _handle(exc: PayrollDomainError):
    from fastapi import HTTPException

    raise HTTPException(status_code=exc.status_code, detail={"error": {"code": exc.code, "message": exc.message}})


# ── Salary structures ─────────────────────────────────────────────────

@router.post("/salary-structures", response_model=SalaryStructureOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_roles("company_admin", "hr_manager"))])
async def create_salary_structure(payload: SalaryStructureCreate, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    obj = await svc.repo.create_structure(company_id=user.company_id, created_by=user.employee_id, **payload.model_dump())
    await svc.repo.session.commit()
    return obj


@router.get("/salary-structures/{employee_id}", response_model=list[SalaryStructureOut])
async def list_salary_structures(employee_id: uuid.UUID, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    return await svc.repo.list_structures(user.company_id, employee_id)


@router.post("/bonuses", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_roles("company_admin", "hr_manager", "finance_manager"))])
async def create_bonus(payload: BonusCreate, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    obj = await svc.repo.create_bonus(company_id=user.company_id, **payload.model_dump())
    await svc.repo.session.commit()
    return {"id": str(obj.id), "status": "created"}


# ── Payroll runs ──────────────────────────────────────────────────────

@router.post("/runs", response_model=PayrollRunOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_roles("company_admin", "hr_manager", "payroll_admin"))])
async def create_run(payload: PayrollRunCreate, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    try:
        run = await svc.create_run(company_id=user.company_id, initiated_by=user.employee_id, **payload.model_dump())
        await svc.repo.session.commit()
        return run
    except PayrollDomainError as e:
        await svc.repo.session.rollback()
        _handle(e)


@router.get("/runs", response_model=PaginatedResponse[PayrollRunOut])
async def list_runs(pagination: PaginationParams = Depends(pagination_params), user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    rows, total = await svc.repo.list_runs(user.company_id, page=pagination.page, page_size=pagination.page_size)
    return PaginatedResponse.create(rows, total, pagination)


@router.get("/runs/{run_id}", response_model=PayrollRunOut)
async def get_run(run_id: uuid.UUID, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    from fastapi import HTTPException

    run = await svc.repo.get_run(user.company_id, run_id)
    if not run:
        raise HTTPException(404, detail={"error": {"code": "PAYROLL_RUN_NOT_FOUND", "message": "Run not found"}})
    return run


@router.get("/runs/{run_id}/items", response_model=PaginatedResponse[PayrollRunItemOut])
async def list_run_items(run_id: uuid.UUID, pagination: PaginationParams = Depends(pagination_params), user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    rows, total = await svc.repo.list_run_items(user.company_id, run_id, page=pagination.page, page_size=pagination.page_size)
    return PaginatedResponse.create(rows, total, pagination)


@router.post("/runs/{run_id}/calculate", dependencies=[Depends(require_roles("company_admin", "payroll_admin"))])
async def trigger_calculate(run_id: uuid.UUID, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    try:
        await svc.transition_run(user.company_id, run_id, PayrollRunStatus.CALCULATING, user.employee_id)
        await svc.repo.session.commit()
        # In production: dispatch Celery chord here. For now, mark calculated directly (sync demo)
        await svc.transition_run(user.company_id, run_id, PayrollRunStatus.CALCULATED, user.employee_id)
        await svc.repo.session.commit()
        return {"status": "calculating"}
    except PayrollDomainError as e:
        await svc.repo.session.rollback()
        _handle(e)


@router.post("/runs/{run_id}/approve", dependencies=[Depends(require_roles("finance_manager", "company_admin"))])
async def approve_run(run_id: uuid.UUID, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    try:
        # Move to under_review first if still calculated, then approved (two-step)
        run = await svc.repo.get_run(user.company_id, run_id)
        if run and run.status == PayrollRunStatus.CALCULATED:
            await svc.transition_run(user.company_id, run_id, PayrollRunStatus.UNDER_REVIEW, user.employee_id)
        await svc.transition_run(user.company_id, run_id, PayrollRunStatus.APPROVED, user.employee_id)
        await svc.repo.session.commit()
        return {"status": "approved"}
    except PayrollDomainError as e:
        await svc.repo.session.rollback()
        _handle(e)


@router.post("/runs/{run_id}/finalize", dependencies=[Depends(require_roles("company_admin", "payroll_admin"))])
async def finalize_run(run_id: uuid.UUID, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    try:
        await svc.transition_run(user.company_id, run_id, PayrollRunStatus.FINALIZED, user.employee_id)
        await svc.repo.session.commit()
        return {"status": "finalized"}
    except PayrollDomainError as e:
        await svc.repo.session.rollback()
        _handle(e)


@router.post("/runs/{run_id}/mark-paid", dependencies=[Depends(require_roles("finance_manager", "company_admin"))])
async def mark_paid(run_id: uuid.UUID, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    try:
        await svc.transition_run(user.company_id, run_id, PayrollRunStatus.PAID, user.employee_id)
        await svc.repo.session.commit()
        return {"status": "paid"}
    except PayrollDomainError as e:
        await svc.repo.session.rollback()
        _handle(e)


# ── Payslips & exports ────────────────────────────────────────────────

@router.get("/payslips/me")
async def my_payslip(period: str = "", user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    """Employee's own payslip — returns signed URL (S3 or local)."""
    from sqlalchemy import select
    from app.modules.payroll.models.payroll import PayrollRunItem

    # Find latest finalized item for this employee
    stmt = (
        select(PayrollRunItem)
        .where(PayrollRunItem.company_id == user.company_id, PayrollRunItem.employee_id == user.employee_id)
        .order_by(PayrollRunItem.payroll_run_id.desc())
        .limit(1)
    )
    row = (await svc.repo.session.execute(stmt)).scalar_one_or_none()
    if not row or not row.payslip_pdf_url:
        return {"payslip_url": None, "detail": "No finalized payslip yet"}
    return {"payslip_url": row.payslip_pdf_url, "net_pay": str(row.net_pay), "period": period or "latest"}


@router.get("/payslips/{employee_id}")
async def employee_payslip(employee_id: uuid.UUID, period: str = "", user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    from sqlalchemy import select
    from app.modules.payroll.models.payroll import PayrollRunItem

    stmt = select(PayrollRunItem).where(PayrollRunItem.company_id == user.company_id, PayrollRunItem.employee_id == employee_id).order_by(PayrollRunItem.payroll_run_id.desc()).limit(1)
    row = (await svc.repo.session.execute(stmt)).scalar_one_or_none()
    if not row or not row.payslip_pdf_url:
        return {"payslip_url": None}
    return {"payslip_url": row.payslip_pdf_url, "net_pay": str(row.net_pay)}


@router.get("/reports/export")
async def export_report(run_id: uuid.UUID, format: str = "xlsx", user: CurrentUser = Depends(get_current_user)):
    from app.modules.payroll.reports.payroll_export import csv_stream, xlsx_stream

    if format.lower() == "csv":
        return csv_stream(user.company_id, run_id)
    return xlsx_stream(user.company_id, run_id)


@router.post("/runs/{run_id}/generate-payslips", dependencies=[Depends(require_roles("company_admin", "payroll_admin"))])
async def generate_payslips(run_id: uuid.UUID, user: CurrentUser = Depends(get_current_user), svc: PayrollService = Depends(get_payroll_service)):
    """Bulk generate payslip PDFs for a finalized run (idempotent)."""
    from sqlalchemy import select
    from app.modules.payroll.models.payroll import PayrollRun, PayrollRunItem
    from app.modules.payroll.reports.payslip_renderer import build_payslip_context, generate_and_store_payslip

    run = await svc.repo.get_run(user.company_id, run_id)
    if not run:
        from fastapi import HTTPException

        raise HTTPException(404, detail={"error": {"code": "PAYROLL_RUN_NOT_FOUND", "message": "Run not found"}})
    if run.status != PayrollRunStatus.FINALIZED:
        from fastapi import HTTPException

        raise HTTPException(409, detail={"error": {"code": "RUN_NOT_FINALIZED", "message": "Only finalized runs can generate payslips"}})

    stmt = select(PayrollRunItem).where(PayrollRunItem.payroll_run_id == run_id)
    items = (await svc.repo.session.execute(stmt)).scalars().all()
    generated = 0
    for item in items:
        if item.payslip_pdf_url:
            continue  # already generated — idempotent
        ctx = build_payslip_context(
            payroll_run_id=run.id,
            run_period_start=str(run.period_start),
            run_period_end=str(run.period_end),
            formula_version=run.formula_version,
            employee_id=item.employee_id,
            employee_name=str(item.employee_id)[:8],
            line_items=item.line_items or {},
            components={},
        )
        url = await generate_and_store_payslip(company_id=user.company_id, payroll_run_id=run.id, employee_id=item.employee_id, context=ctx)
        item.payslip_pdf_url = url
        generated += 1
    await svc.repo.session.commit()
    return {"generated": generated, "total": len(items)}
