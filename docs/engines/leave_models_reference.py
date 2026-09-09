"""
Leave Management domain models.

Design notes:
- Multi-tenant: every table carries company_id and is always queried scoped
  to the current tenant (enforced in the repository layer, never trusted
  from client input).
- LeaveType is per-company configurable (not a global enum) so each tenant
  can define their own leave policy (Casual, Sick, Earned, Maternity, etc.)
- LeaveBalance is materialized per employee/leave_type/year and updated by
  the accrual engine (Celery beat job) rather than computed on the fly,
  so reporting queries stay cheap.
- LeaveApplication carries a full approval trail via LeaveApprovalStep,
  supporting multi-level approval chains (e.g. Manager -> HR -> Admin).

Merge/hardening pass changes (see MERGE_NOTES.md for full list):
- Added LeaveType.max_consecutive_days (nullable = no cap) — the original
  upload validated notice period and document proof but never capped how
  many consecutive days a single application could request, which was a
  named requirement (e.g. Casual leave rarely allows 2+ weeks at once).
"""
from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class AccrualFrequency(str, enum.Enum):
    MONTHLY = "monthly"
    YEARLY = "yearly"
    NONE = "none"  # fixed allotment, no periodic accrual


class LeaveApplicationStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    ESCALATED = "escalated"


class LeaveDurationType(str, enum.Enum):
    FULL_DAY = "full_day"
    FIRST_HALF = "first_half"
    SECOND_HALF = "second_half"


class LeaveType(Base):
    """Per-company configurable leave category (Casual, Sick, Earned, etc.)."""

    __tablename__ = "leave_types"
    __table_args__ = (
        UniqueConstraint("company_id", "code", name="uq_leave_type_company_code"),
        CheckConstraint("max_days_per_year >= 0", name="ck_leave_type_max_days_nonneg"),
        CheckConstraint(
            "max_consecutive_days IS NULL OR max_consecutive_days > 0",
            name="ck_leave_type_max_consecutive_positive",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )

    code: Mapped[str] = mapped_column(String(20), nullable=False)  # e.g. "CL", "SL", "EL"
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    max_days_per_year: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_consecutive_days: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = uncapped
    accrual_frequency: Mapped[AccrualFrequency] = mapped_column(
        Enum(AccrualFrequency, name="accrual_frequency_enum", values_callable=lambda e: [m.value for m in e]), default=AccrualFrequency.MONTHLY
    )
    accrual_rate: Mapped[Numeric] = mapped_column(Numeric(6, 3), nullable=False, default=0)  # days credited per period

    carry_forward_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    max_carry_forward_days: Mapped[int] = mapped_column(Integer, default=0)
    encashable: Mapped[bool] = mapped_column(Boolean, default=False)

    requires_document_proof: Mapped[bool] = mapped_column(Boolean, default=False)  # e.g. medical cert for sick leave
    min_days_notice: Mapped[int] = mapped_column(Integer, default=0)  # advance notice required
    is_paid: Mapped[bool] = mapped_column(Boolean, default=True)
    gender_restriction: Mapped[str | None] = mapped_column(String(10), nullable=True)  # 'male' | 'female' | None

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    balances: Mapped[list["LeaveBalance"]] = relationship(back_populates="leave_type", cascade="all, delete-orphan")
    applications: Mapped[list["LeaveApplication"]] = relationship(back_populates="leave_type")


class LeaveBalance(Base):
    """Materialized per-employee, per-leave-type, per-year balance ledger."""

    __tablename__ = "leave_balances"
    __table_args__ = (
        UniqueConstraint("employee_id", "leave_type_id", "year", name="uq_leave_balance_emp_type_year"),
        CheckConstraint("available_days >= 0", name="ck_leave_balance_nonneg"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    leave_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leave_types.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)

    opening_balance: Mapped[Numeric] = mapped_column(Numeric(6, 2), nullable=False, default=0)
    accrued_days: Mapped[Numeric] = mapped_column(Numeric(6, 2), nullable=False, default=0)
    used_days: Mapped[Numeric] = mapped_column(Numeric(6, 2), nullable=False, default=0)
    carried_forward_days: Mapped[Numeric] = mapped_column(Numeric(6, 2), nullable=False, default=0)
    encashed_days: Mapped[Numeric] = mapped_column(Numeric(6, 2), nullable=False, default=0)
    available_days: Mapped[Numeric] = mapped_column(Numeric(6, 2), nullable=False, default=0)  # denormalized total

    last_accrual_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    leave_type: Mapped["LeaveType"] = relationship(back_populates="balances")


class LeaveApplication(Base):
    """A leave request submitted by an employee, with its approval trail."""

    __tablename__ = "leave_applications"
    __table_args__ = (
        CheckConstraint("end_date >= start_date", name="ck_leave_app_date_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    leave_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leave_types.id", ondelete="RESTRICT"), nullable=False
    )

    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    duration_type: Mapped[LeaveDurationType] = mapped_column(
        Enum(LeaveDurationType, name="leave_duration_type_enum", values_callable=lambda e: [m.value for m in e]), default=LeaveDurationType.FULL_DAY
    )
    total_days: Mapped[Numeric] = mapped_column(Numeric(6, 2), nullable=False)  # computed excluding holidays/weekends

    reason: Mapped[str] = mapped_column(Text, nullable=False)
    document_url: Mapped[str | None] = mapped_column(String(500), nullable=True)  # medical cert, etc.

    status: Mapped[LeaveApplicationStatus] = mapped_column(
        Enum(LeaveApplicationStatus, name="leave_application_status_enum", values_callable=lambda e: [m.value for m in e]),
        default=LeaveApplicationStatus.PENDING,
        index=True,
    )
    current_approval_level: Mapped[int] = mapped_column(Integer, default=1)

    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    leave_type: Mapped["LeaveType"] = relationship(back_populates="applications")
    approval_steps: Mapped[list["LeaveApprovalStep"]] = relationship(
        back_populates="application", cascade="all, delete-orphan", order_by="LeaveApprovalStep.level"
    )


class LeaveApprovalStep(Base):
    """One step in a (possibly multi-level) approval chain for a leave application."""

    __tablename__ = "leave_approval_steps"
    __table_args__ = (
        UniqueConstraint("leave_application_id", "level", name="uq_leave_approval_app_level"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    leave_application_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leave_applications.id", ondelete="CASCADE"), nullable=False
    )
    level: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 = first approver, 2 = escalation, etc.
    approver_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("employees.id"), nullable=False)

    status: Mapped[LeaveApplicationStatus] = mapped_column(
        Enum(LeaveApplicationStatus, name="leave_approval_step_status_enum", values_callable=lambda e: [m.value for m in e]),
        default=LeaveApplicationStatus.PENDING,
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    acted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    application: Mapped["LeaveApplication"] = relationship(back_populates="approval_steps")


class LeavePolicyApprover(Base):
    """
    Per-company approval chain configuration: which role approves at which
    level for a given leave type (falls back to a default chain if a
    leave_type_id-specific row doesn't exist).
    """

    __tablename__ = "leave_policy_approvers"
    __table_args__ = (
        UniqueConstraint("company_id", "leave_type_id", "level", name="uq_leave_policy_company_type_level"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    leave_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leave_types.id", ondelete="CASCADE"), nullable=True
    )
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    approver_role: Mapped[str] = mapped_column(String(50), nullable=False)  # 'reporting_manager' | 'hr_manager' | 'company_admin'
    auto_escalate_after_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
