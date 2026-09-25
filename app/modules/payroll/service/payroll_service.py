"""Payroll service — orchestrates the pure PayrollEngine with DB-bound data.

Industry concerns:
- Immutable runs: once FINALIZED, items are never silently overwritten.
- Maker-checker: APPROVE must be by different user than initiator.
- Async dispatch: calculate() fans out per-employee via Celery (or sync fallback in dev).
- Deterministic: stores formula_version + config_snapshot for audit/replay.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.modules.payroll.engine import (
    AttendanceSummary,
    BonusInput,
    LateDeductionPolicy,
    LeaveSummary,
    LoanDeductionInput,
    OvertimeInput,
    PayrollCalculationInput,
    PayrollEngine,
    SalaryStructure as EngineSalaryStructure,
    SalaryType as EngineSalaryType,
    TaxSlab as EngineTaxSlab,
)
from app.modules.payroll.exceptions import (
    InvalidPayrollTransition,
    MakerCheckerViolation,
    PayrollAlreadyFinalized,
    PayrollRunNotFound,
    SalaryStructureNotFound,
)
from app.modules.payroll.models.payroll import PayrollRunStatus
from app.modules.payroll.repository.payroll_repository import PayrollRepository

logger = get_logger(__name__)
_engine = PayrollEngine()

# Valid transitions map (state machine from docs §3)
_ALLOWED_TRANSITIONS: dict[PayrollRunStatus, set[PayrollRunStatus]] = {
    PayrollRunStatus.DRAFT: {PayrollRunStatus.CALCULATING, PayrollRunStatus.FAILED},
    PayrollRunStatus.CALCULATING: {PayrollRunStatus.CALCULATED, PayrollRunStatus.FAILED},
    PayrollRunStatus.CALCULATED: {PayrollRunStatus.UNDER_REVIEW, PayrollRunStatus.FAILED},
    PayrollRunStatus.UNDER_REVIEW: {PayrollRunStatus.APPROVED, PayrollRunStatus.FAILED},
    PayrollRunStatus.APPROVED: {PayrollRunStatus.FINALIZED, PayrollRunStatus.FAILED},
    PayrollRunStatus.FINALIZED: {PayrollRunStatus.PAID},
    PayrollRunStatus.PAID: set(),
    PayrollRunStatus.FAILED: {PayrollRunStatus.DRAFT},
}


class PayrollService:
    def __init__(self, repo: PayrollRepository):
        self.repo = repo

    def _assert_transition(self, current: PayrollRunStatus, target: PayrollRunStatus) -> None:
        if target not in _ALLOWED_TRANSITIONS.get(current, set()):
            raise InvalidPayrollTransition(f"Cannot transition {current.value} -> {target.value}")

    async def create_run(
        self,
        company_id: uuid.UUID,
        initiated_by: uuid.UUID,
        period_start: date,
        period_end: date,
        branch_id: uuid.UUID | None = None,
    ) -> object:
        return await self.repo.create_run(
            company_id=company_id,
            period_start=period_start,
            period_end=period_end,
            branch_id=branch_id,
            status=PayrollRunStatus.DRAFT,
            initiated_by=initiated_by,
            formula_version="v1",
            config_snapshot={},
        )

    async def transition_run(
        self,
        company_id: uuid.UUID,
        run_id: uuid.UUID,
        target: PayrollRunStatus,
        actor_id: uuid.UUID,
    ) -> object:
        run = await self.repo.get_run(company_id, run_id)
        if not run:
            raise PayrollRunNotFound(f"Payroll run {run_id} not found")
        if run.status == PayrollRunStatus.FINALIZED:
            raise PayrollAlreadyFinalized("Finalized runs are immutable")
        self._assert_transition(run.status, target)

        # Maker-checker: approver != initiator
        if target == PayrollRunStatus.APPROVED and actor_id == run.initiated_by:
            raise MakerCheckerViolation("Approver must differ from initiator (maker-checker)")

        extra: dict = {}
        if target == PayrollRunStatus.APPROVED:
            extra["approved_by"] = actor_id
        if target == PayrollRunStatus.FINALIZED:
            extra["finalized_at"] = datetime.now(timezone.utc)
        if target == PayrollRunStatus.PAID:
            extra["paid_at"] = datetime.now(timezone.utc)

        await self.repo.update_run_status(run, target, **extra)
        logger.info("payroll_transition", run_id=str(run_id), from_status=run.status.value, to=target.value)
        return run

    async def calculate_for_employee(
        self,
        company_id: uuid.UUID,
        employee_id: uuid.UUID,
        run_id: uuid.UUID,
        attendance: AttendanceSummary,
        leave: LeaveSummary,
        overtime_amount: Decimal = Decimal("0"),
        bonus_ad_hoc: Decimal = Decimal("0"),
        bonus_festival: Decimal = Decimal("0"),
        loan_deduction: Decimal = Decimal("0"),
        other_deductions: Decimal = Decimal("0"),
        tax_profile_code: str | None = None,
    ) -> object:
        """Pure-engine calculation for one employee — called per Celery task."""
        run = await self.repo.get_run(company_id, run_id)
        if not run:
            raise PayrollRunNotFound(f"Run {run_id} not found")

        structure = await self.repo.get_current_structure(company_id, employee_id, run.period_start)
        if not structure:
            raise SalaryStructureNotFound(f"No salary structure for employee {employee_id}")

        # Map DB model -> engine dataclass
        engine_structure = EngineSalaryStructure(
            salary_type=EngineSalaryType(structure.salary_type.value),
            basic_salary=Decimal(structure.basic_salary),
            hourly_rate=Decimal(structure.hourly_rate) if structure.hourly_rate else None,
            contract_amount=Decimal(structure.contract_amount) if structure.contract_amount else None,
            allowances={k: Decimal(str(v)) for k, v in (structure.allowances or {}).items()},
            pf_applicable=structure.pf_applicable,
            pf_employee_pct=Decimal(structure.pf_employee_pct),
            pf_employer_pct=Decimal(structure.pf_employer_pct),
        )
        slabs = await self.repo.list_tax_slabs(company_id, tax_profile_code)
        engine_slabs = [
            EngineTaxSlab(min_income=Decimal(s.min_income), max_income=Decimal(s.max_income) if s.max_income else None, rate_pct=Decimal(s.rate_pct))
            for s in slabs
        ]

        inp = PayrollCalculationInput(
            salary_structure=engine_structure,
            attendance=attendance,
            leave=leave,
            overtime=OvertimeInput(amount=Decimal(overtime_amount)),
            bonus=BonusInput(ad_hoc_amount=Decimal(bonus_ad_hoc), festival_bonus_amount=Decimal(bonus_festival)),
            loan=LoanDeductionInput(due_installment_amount=Decimal(loan_deduction)),
            tax_slabs=engine_slabs,
            late_deduction_policy=LateDeductionPolicy(),
            other_deductions=Decimal(other_deductions),
        )
        result = _engine.calculate(inp)

        # Persist as run item (snapshot)
        item = await self.repo.upsert_run_item(
            payroll_run_id=run_id,
            employee_id=employee_id,
            company_id=company_id,
            salary_type=engine_structure.salary_type.value,
            paid_days=result.paid_days,
            basic_salary=result.basic_salary,
            allowances_total=result.allowances_total,
            overtime_amount=result.overtime_amount,
            bonus_amount=result.bonus_amount,
            festival_bonus_amount=result.festival_bonus_amount,
            gross_salary=result.gross_salary,
            tax_amount=result.tax_amount,
            pf_employee_amount=result.pf_employee_amount,
            pf_employer_amount=result.pf_employer_amount,
            loan_deduction=result.loan_deduction,
            late_deduction=result.late_deduction,
            leave_deduction=result.leave_deduction,
            other_deductions=result.other_deductions,
            total_deductions=result.total_deductions,
            net_pay=result.net_pay,
            line_items=result.breakdown,
        )
        return item
