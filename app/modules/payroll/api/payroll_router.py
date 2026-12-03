"""Payroll administration, monthly runs and employee payslips."""
from __future__ import annotations
import uuid
from datetime import date
from decimal import Decimal
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import CurrentUser, get_current_user, require_roles
from app.modules.payroll.models.payroll import PayrollRun, PayrollRunItem, PayrollTaxSlab, SalaryStructure
from app.modules.payroll.service.payroll_service import PayrollService

router = APIRouter(prefix="/api/v1/payroll", tags=["Payroll"])
hr_access = ["company_admin", "hr_manager"]


class SalaryStructureIn(BaseModel):
    salary_type: Literal["monthly", "hourly", "contract"] = "monthly"
    basic_salary: Decimal = Field(default=Decimal("0"), ge=0)
    hourly_rate: Decimal | None = Field(default=None, ge=0)
    contract_amount: Decimal | None = Field(default=None, ge=0)
    allowances: dict[str, Decimal] = Field(default_factory=dict)
    pf_applicable: bool = False
    pf_employee_pct: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    pf_employer_pct: Decimal = Field(default=Decimal("0"), ge=0, le=100)

    @model_validator(mode="after")
    def validate_salary_fields(self):
        if self.salary_type == "monthly" and self.basic_salary <= 0:
            raise ValueError("Monthly salary requires a positive basic_salary.")
        if self.salary_type == "hourly" and (self.hourly_rate is None or self.hourly_rate <= 0):
            raise ValueError("Hourly salary requires a positive hourly_rate.")
        if self.salary_type == "contract" and (self.contract_amount is None or self.contract_amount <= 0):
            raise ValueError("Contract salary requires a positive contract_amount.")
        if any(value < 0 for value in self.allowances.values()):
            raise ValueError("Allowances cannot be negative.")
        return self


class SalaryStructureOut(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    salary_type: str
    basic_salary: Decimal
    hourly_rate: Decimal | None
    contract_amount: Decimal | None
    allowances: dict
    pf_applicable: bool
    pf_employee_pct: Decimal
    pf_employer_pct: Decimal
    model_config = {"from_attributes": True}


class PayrollAdjustmentIn(BaseModel):
    period_start: date
    period_end: date
    ad_hoc_bonus: Decimal = Field(default=Decimal("0"), ge=0)
    festival_bonus: Decimal = Field(default=Decimal("0"), ge=0)
    loan_deduction: Decimal = Field(default=Decimal("0"), ge=0)
    other_deductions: Decimal = Field(default=Decimal("0"), ge=0)
    notes: str | None = Field(default=None, max_length=500)


class TaxSlabIn(BaseModel):
    min_income: Decimal = Field(ge=0)
    max_income: Decimal | None = Field(default=None, gt=0)
    rate_pct: Decimal = Field(ge=0, le=100)


class TaxSlabReplace(BaseModel):
    slabs: list[TaxSlabIn] = Field(min_length=1, max_length=20)


class TaxSlabOut(BaseModel):
    id: uuid.UUID
    min_income: Decimal
    max_income: Decimal | None
    rate_pct: Decimal
    model_config = {"from_attributes": True}


class PayrollRunCreate(BaseModel):
    period_start: date
    period_end: date


class PayrollRunOut(BaseModel):
    id: uuid.UUID
    period_start: date
    period_end: date
    status: str
    created_at: object | None
    calculated_at: object | None
    finalized_at: object | None
    model_config = {"from_attributes": True}


class PayrollRunItemOut(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    gross_salary: Decimal
    total_deductions: Decimal
    net_pay: Decimal
    components: dict
    model_config = {"from_attributes": True}


@router.post("/salary-structures/{employee_id}", response_model=SalaryStructureOut,
             status_code=status.HTTP_200_OK, dependencies=[Depends(require_roles(*hr_access))])
async def save_salary_structure(employee_id: uuid.UUID, payload: SalaryStructureIn,
                                user: CurrentUser = Depends(get_current_user),
                                session: AsyncSession = Depends(get_db_session)):
    try:
        structure = await PayrollService(session).save_salary_structure(
            user.company_id, employee_id, payload.model_dump()
        )
        await session.commit()
        return structure
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/salary-structures/me", response_model=SalaryStructureOut)
async def my_salary_structure(user: CurrentUser = Depends(get_current_user),
                              session: AsyncSession = Depends(get_db_session)):
    structure = (await session.execute(select(SalaryStructure).where(
        SalaryStructure.company_id == user.company_id,
        SalaryStructure.employee_id == user.employee_id,
        SalaryStructure.is_active.is_(True),
    ))).scalar_one_or_none()
    if structure is None:
        raise HTTPException(status_code=404, detail="Salary structure not found.")
    return structure


@router.post("/adjustments/{employee_id}", status_code=status.HTTP_200_OK,
             dependencies=[Depends(require_roles(*hr_access))])
async def save_payroll_adjustment(employee_id: uuid.UUID, payload: PayrollAdjustmentIn,
                                  user: CurrentUser = Depends(get_current_user),
                                  session: AsyncSession = Depends(get_db_session)):
    try:
        adjustment = await PayrollService(session).save_adjustment(
            user.company_id, employee_id, payload.period_start, payload.period_end,
            payload.model_dump(exclude={"period_start", "period_end"}),
        )
        await session.commit()
        return {
            "id": str(adjustment.id),
            "employee_id": str(adjustment.employee_id),
            "period_start": adjustment.period_start,
            "period_end": adjustment.period_end,
            "ad_hoc_bonus": adjustment.ad_hoc_bonus,
            "festival_bonus": adjustment.festival_bonus,
            "loan_deduction": adjustment.loan_deduction,
            "other_deductions": adjustment.other_deductions,
        }
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/tax-slabs", response_model=list[TaxSlabOut],
             dependencies=[Depends(require_roles("company_admin"))])
async def replace_tax_slabs(payload: TaxSlabReplace, user: CurrentUser = Depends(get_current_user),
                            session: AsyncSession = Depends(get_db_session)):
    try:
        rows = await PayrollService(session).replace_tax_slabs(
            user.company_id, [item.model_dump() for item in payload.slabs]
        )
        await session.commit()
        return rows
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/tax-slabs", response_model=list[TaxSlabOut],
            dependencies=[Depends(require_roles(*hr_access))])
async def list_tax_slabs(user: CurrentUser = Depends(get_current_user),
                         session: AsyncSession = Depends(get_db_session)):
    return await PayrollService(session).list_tax_slabs(user.company_id)


@router.post("/runs", response_model=PayrollRunOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_roles(*hr_access))])
async def create_payroll_run(payload: PayrollRunCreate, user: CurrentUser = Depends(get_current_user),
                             session: AsyncSession = Depends(get_db_session)):
    try:
        run = await PayrollService(session).create_monthly_run(
            user.company_id, user.employee_id, payload.period_start, payload.period_end
        )
        await session.commit()
        return run
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/runs", response_model=list[PayrollRunOut],
            dependencies=[Depends(require_roles(*hr_access))])
async def list_payroll_runs(user: CurrentUser = Depends(get_current_user),
                            session: AsyncSession = Depends(get_db_session)):
    result = await session.execute(select(PayrollRun).where(
        PayrollRun.company_id == user.company_id
    ).order_by(PayrollRun.period_start.desc()))
    return list(result.scalars().all())


@router.get("/runs/{run_id}", response_model=list[PayrollRunItemOut],
            dependencies=[Depends(require_roles(*hr_access))])
async def payroll_run_items(run_id: uuid.UUID, user: CurrentUser = Depends(get_current_user),
                            session: AsyncSession = Depends(get_db_session)):
    run = (await session.execute(select(PayrollRun).where(
        PayrollRun.id == run_id, PayrollRun.company_id == user.company_id
    ))).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="Payroll run not found.")
    return await PayrollService(session).get_run_items(user.company_id, run_id)


@router.post("/runs/{run_id}/finalize", response_model=PayrollRunOut,
             dependencies=[Depends(require_roles("company_admin"))])
async def finalize_payroll_run(run_id: uuid.UUID, user: CurrentUser = Depends(get_current_user),
                               session: AsyncSession = Depends(get_db_session)):
    try:
        run = await PayrollService(session).finalize_run(user.company_id, run_id)
        await session.commit()
        return run
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/payslips/me", response_model=PayrollRunItemOut)
async def my_payslip(year: int = Query(ge=2000, le=2100), month: int = Query(ge=1, le=12),
                     user: CurrentUser = Depends(get_current_user),
                     session: AsyncSession = Depends(get_db_session)):
    result = await PayrollService(session).get_my_payslips(user.company_id, user.employee_id, year, month)
    if result is None:
        raise HTTPException(status_code=404, detail="Finalized payslip not found for this period.")
    return result[0]


@router.get("/payslips/{employee_id}", response_model=PayrollRunItemOut,
            dependencies=[Depends(require_roles(*hr_access))])
async def employee_payslip(employee_id: uuid.UUID, year: int = Query(ge=2000, le=2100),
                           month: int = Query(ge=1, le=12),
                           user: CurrentUser = Depends(get_current_user),
                           session: AsyncSession = Depends(get_db_session)):
    result = await PayrollService(session).get_my_payslips(user.company_id, employee_id, year, month)
    if result is None:
        raise HTTPException(status_code=404, detail="Finalized payslip not found for this period.")
    return result[0]
