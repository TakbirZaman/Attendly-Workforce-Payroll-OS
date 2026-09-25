"""Payroll repository — all queries are company_id scoped."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.payroll.models.payroll import (
    Bonus,
    PayrollRun,
    PayrollRunItem,
    PayrollRunStatus,
    SalaryStructure,
    TaxSlab,
)


class PayrollRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    # ── SalaryStructure ───────────────────────────────────────────────
    async def get_current_structure(self, company_id: uuid.UUID, employee_id: uuid.UUID, as_of: date) -> SalaryStructure | None:
        stmt = (
            select(SalaryStructure)
            .where(
                SalaryStructure.company_id == company_id,
                SalaryStructure.employee_id == employee_id,
                SalaryStructure.effective_from <= as_of,
                (SalaryStructure.effective_to.is_(None)) | (SalaryStructure.effective_to >= as_of),
            )
            .order_by(SalaryStructure.effective_from.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def create_structure(self, **fields) -> SalaryStructure:
        obj = SalaryStructure(**fields)
        self.session.add(obj)
        await self.session.flush()
        return obj

    async def list_structures(self, company_id: uuid.UUID, employee_id: uuid.UUID) -> list[SalaryStructure]:
        stmt = select(SalaryStructure).where(SalaryStructure.company_id == company_id, SalaryStructure.employee_id == employee_id).order_by(SalaryStructure.effective_from.desc())
        return list((await self.session.execute(stmt)).scalars().all())

    # ── Tax slabs ─────────────────────────────────────────────────────
    async def list_tax_slabs(self, company_id: uuid.UUID, profile_code: str | None = None) -> list[TaxSlab]:
        stmt = select(TaxSlab).where(TaxSlab.company_id == company_id)
        if profile_code:
            stmt = stmt.where(TaxSlab.tax_profile_code == profile_code)
        return list((await self.session.execute(stmt)).scalars().all())

    # ── PayrollRun ────────────────────────────────────────────────────
    async def create_run(self, **fields) -> PayrollRun:
        obj = PayrollRun(**fields)
        self.session.add(obj)
        await self.session.flush()
        return obj

    async def get_run(self, company_id: uuid.UUID, run_id: uuid.UUID) -> PayrollRun | None:
        stmt = select(PayrollRun).where(PayrollRun.id == run_id, PayrollRun.company_id == company_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_runs(self, company_id: uuid.UUID, page: int = 1, page_size: int = 20) -> tuple[list[PayrollRun], int]:
        total = (await self.session.execute(select(func.count()).select_from(PayrollRun).where(PayrollRun.company_id == company_id))).scalar_one()
        stmt = select(PayrollRun).where(PayrollRun.company_id == company_id).order_by(PayrollRun.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        rows = list((await self.session.execute(stmt)).scalars().all())
        return rows, total

    async def update_run_status(self, run: PayrollRun, status: PayrollRunStatus, **extra) -> PayrollRun:
        run.status = status
        for k, v in extra.items():
            setattr(run, k, v)
        await self.session.flush()
        return run

    # ── Run items ─────────────────────────────────────────────────────
    async def upsert_run_item(self, **fields) -> PayrollRunItem:
        # Check existing
        stmt = select(PayrollRunItem).where(PayrollRunItem.payroll_run_id == fields["payroll_run_id"], PayrollRunItem.employee_id == fields["employee_id"])
        existing = (await self.session.execute(stmt)).scalar_one_or_none()
        if existing:
            for k, v in fields.items():
                setattr(existing, k, v)
            await self.session.flush()
            return existing
        obj = PayrollRunItem(**fields)
        self.session.add(obj)
        await self.session.flush()
        return obj

    async def list_run_items(self, company_id: uuid.UUID, run_id: uuid.UUID, page: int = 1, page_size: int = 50) -> tuple[list[PayrollRunItem], int]:
        total = (await self.session.execute(select(func.count()).select_from(PayrollRunItem).where(PayrollRunItem.payroll_run_id == run_id))).scalar_one()
        stmt = select(PayrollRunItem).where(PayrollRunItem.payroll_run_id == run_id).offset((page - 1) * page_size).limit(page_size)
        rows = list((await self.session.execute(stmt)).scalars().all())
        return rows, total

    # ── Bonus ─────────────────────────────────────────────────────────
    async def create_bonus(self, **fields) -> Bonus:
        obj = Bonus(**fields)
        self.session.add(obj)
        await self.session.flush()
        return obj
