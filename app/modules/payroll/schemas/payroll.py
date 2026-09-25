from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from app.modules.payroll.models.payroll import PayrollRunStatus, SalaryType


class SalaryStructureCreate(BaseModel):
    employee_id: uuid.UUID
    salary_type: SalaryType = SalaryType.MONTHLY
    basic_salary: Decimal = Field(..., ge=0)
    hourly_rate: Decimal | None = Field(None, ge=0)
    contract_amount: Decimal | None = Field(None, ge=0)
    allowances: dict[str, Decimal] = Field(default_factory=dict)
    pf_applicable: bool = True
    pf_employee_pct: Decimal = Field(default=Decimal("8.0"), ge=0, le=100)
    pf_employer_pct: Decimal = Field(default=Decimal("8.0"), ge=0, le=100)
    effective_from: date


class SalaryStructureOut(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    salary_type: SalaryType
    basic_salary: Decimal
    hourly_rate: Decimal | None
    contract_amount: Decimal | None
    allowances: dict
    pf_applicable: bool
    effective_from: date
    effective_to: date | None

    model_config = {"from_attributes": True}


class PayrollRunCreate(BaseModel):
    period_start: date
    period_end: date
    branch_id: uuid.UUID | None = None


class PayrollRunOut(BaseModel):
    id: uuid.UUID
    period_start: date
    period_end: date
    branch_id: uuid.UUID | None
    status: PayrollRunStatus
    formula_version: str
    initiated_by: uuid.UUID
    approved_by: uuid.UUID | None
    created_at: datetime

    model_config = {"from_attributes": True}


class PayrollRunItemOut(BaseModel):
    id: uuid.UUID
    payroll_run_id: uuid.UUID
    employee_id: uuid.UUID
    gross_salary: Decimal
    total_deductions: Decimal
    net_pay: Decimal
    line_items: dict

    model_config = {"from_attributes": True}


class BonusCreate(BaseModel):
    employee_id: uuid.UUID
    bonus_type: str = Field(..., pattern="^(ad_hoc|festival|performance)$")
    amount: Decimal | None = Field(None, ge=0)
    percent_of_basic: Decimal | None = Field(None, ge=0, le=1000)
    period: date
    reason: str | None = None
