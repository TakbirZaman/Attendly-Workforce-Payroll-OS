from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from app.modules.leave.models.leave import (
    AccrualFrequency,
    LeaveApplicationStatus,
    LeaveDurationType,
)


# ---------- LeaveType ----------

class LeaveTypeCreate(BaseModel):
    code: str = Field(..., max_length=20)
    name: str = Field(..., max_length=100)
    description: str | None = None
    max_days_per_year: int = Field(..., ge=0)
    max_consecutive_days: int | None = Field(default=None, gt=0)
    accrual_frequency: AccrualFrequency = AccrualFrequency.MONTHLY
    accrual_rate: Decimal = Field(default=Decimal("0"), ge=0)
    carry_forward_allowed: bool = False
    max_carry_forward_days: int = Field(default=0, ge=0)
    encashable: bool = False
    requires_document_proof: bool = False
    min_days_notice: int = Field(default=0, ge=0)
    is_paid: bool = True
    gender_restriction: str | None = None

    @field_validator("gender_restriction")
    @classmethod
    def validate_gender(cls, v):
        if v is not None and v not in ("male", "female"):
            raise ValueError("gender_restriction must be 'male', 'female' or null")
        return v


class LeaveTypeUpdate(BaseModel):
    name: str | None = Field(None, max_length=100)
    description: str | None = None
    max_days_per_year: int | None = Field(None, ge=0)
    max_consecutive_days: int | None = Field(default=None, gt=0)
    accrual_frequency: AccrualFrequency | None = None
    accrual_rate: Decimal | None = Field(None, ge=0)
    carry_forward_allowed: bool | None = None
    max_carry_forward_days: int | None = Field(None, ge=0)
    encashable: bool | None = None
    requires_document_proof: bool | None = None
    min_days_notice: int | None = Field(None, ge=0)
    is_paid: bool | None = None
    is_active: bool | None = None


class LeaveTypeOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    max_days_per_year: int
    max_consecutive_days: int | None
    accrual_frequency: AccrualFrequency
    accrual_rate: Decimal
    carry_forward_allowed: bool
    max_carry_forward_days: int
    encashable: bool
    requires_document_proof: bool
    min_days_notice: int
    is_paid: bool
    gender_restriction: str | None
    is_active: bool

    model_config = {"from_attributes": True}


# ---------- LeaveBalance ----------

class LeaveBalanceOut(BaseModel):
    leave_type_id: uuid.UUID
    leave_type_code: str
    year: int
    opening_balance: Decimal
    accrued_days: Decimal
    used_days: Decimal
    carried_forward_days: Decimal
    encashed_days: Decimal
    available_days: Decimal

    model_config = {"from_attributes": True}


# ---------- LeaveApplication ----------

class LeaveApplicationCreate(BaseModel):
    leave_type_id: uuid.UUID
    start_date: date
    end_date: date
    duration_type: LeaveDurationType = LeaveDurationType.FULL_DAY
    reason: str = Field(..., min_length=3, max_length=2000)
    document_url: str | None = None

    @field_validator("end_date")
    @classmethod
    def validate_date_order(cls, v, info):
        start = info.data.get("start_date")
        if start and v < start:
            raise ValueError("end_date must be on or after start_date")
        return v


class LeaveApprovalDecision(BaseModel):
    approve: bool
    comment: str | None = Field(None, max_length=1000)


class LeaveApprovalStepOut(BaseModel):
    level: int
    approver_id: uuid.UUID
    status: LeaveApplicationStatus
    comment: str | None
    acted_at: datetime | None

    model_config = {"from_attributes": True}


class LeaveApplicationOut(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    leave_type_id: uuid.UUID
    start_date: date
    end_date: date
    duration_type: LeaveDurationType
    total_days: Decimal
    reason: str
    document_url: str | None
    status: LeaveApplicationStatus
    current_approval_level: int
    applied_at: datetime
    decided_at: datetime | None
    approval_steps: list[LeaveApprovalStepOut] = []

    model_config = {"from_attributes": True}


class LeaveApplicationListParams(BaseModel):
    employee_id: uuid.UUID | None = None
    status: LeaveApplicationStatus | None = None
    leave_type_id: uuid.UUID | None = None
    start_date_from: date | None = None
    start_date_to: date | None = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
