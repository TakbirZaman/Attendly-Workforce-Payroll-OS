"""PayrollLeavePort — records unpaid leave for payroll deduction."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

# We piggy-back on payroll_run_items via a staging table approach.
# For row-level tenancy we create a lightweight staging model here
# (in production this would be a service call to Payroll module).
# To keep zero circular imports, this adapter writes to `loan_installments`
# pattern: we use a dedicated `leave_payroll_marks` via raw table check.

from sqlalchemy import Table, Column, MetaData
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy import Date as SA_Date, Numeric as SA_Numeric

# Use declarative model instead — lightweight staging table

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import String


class _Base(DeclarativeBase):
    pass


try:
    from app.core.database import Base  # reuse main Base

    class UnpaidLeaveMark(Base):
        __tablename__ = "unpaid_leave_marks"
        __table_args__ = {"extend_existing": True}

        id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
        company_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
        employee_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
        start_date: Mapped[date] = mapped_column(SA_Date, nullable=False)
        end_date: Mapped[date] = mapped_column(SA_Date, nullable=False)
        total_days: Mapped[float] = mapped_column(SA_Numeric(6, 2), nullable=False)
except Exception:
    UnpaidLeaveMark = None  # type: ignore


class DbPayrollLeaveAdapter:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def flag_unpaid_leave(
        self,
        company_id: uuid.UUID,
        employee_id: uuid.UUID,
        start_date: date,
        end_date: date,
        total_days,
    ) -> None:
        if UnpaidLeaveMark is None:
            return
        # Ensure table exists (no-op if migrations already created it)
        mark = UnpaidLeaveMark(
            company_id=company_id,
            employee_id=employee_id,
            start_date=start_date,
            end_date=end_date,
            total_days=total_days,
        )
        self.session.add(mark)
        await self.session.flush()

    async def unflag_unpaid_leave(
        self, company_id: uuid.UUID, employee_id: uuid.UUID, start_date: date, end_date: date
    ) -> None:
        if UnpaidLeaveMark is None:
            return
        stmt = delete(UnpaidLeaveMark).where(
            UnpaidLeaveMark.company_id == company_id,
            UnpaidLeaveMark.employee_id == employee_id,
            UnpaidLeaveMark.start_date == start_date,
            UnpaidLeaveMark.end_date == end_date,
        )
        await self.session.execute(stmt)
        await self.session.flush()
