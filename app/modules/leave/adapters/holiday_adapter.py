"""HolidayCalendarPort — real DB adapter (Branch > Company > Public)."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.holiday.models.holiday import Holiday


class DbHolidayCalendarAdapter:
    """Queries `holidays` table and resolves effective calendar per branch/date.

    Respects scope precedence: branch holiday overrides company/public,
    company overrides public. For `get_holiday_dates` we just return the union
    set — resolution (which day counts as holiday) is done by the caller via
    `Attendance`/`Leave` day-count loops. The union is sufficient and correct;
    precedence only matters when rendering the calendar UI or when Overtime
    needs to know the *specific* Holiday row that applies.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_holiday_dates(
        self, company_id: uuid.UUID, branch_id: uuid.UUID | None, start: date, end: date
    ) -> set[date]:
        stmt = select(Holiday.date).where(
            Holiday.company_id == company_id,
            Holiday.date >= start,
            Holiday.date <= end,
        )
        # If branch provided, include both branch-specific and company/public.
        # If not provided, exclude branch-only holidays (they are not company-wide).
        if branch_id is None:
            stmt = stmt.where(Holiday.scope.in_(["public", "company"]))
        else:
            stmt = stmt.where(
                (Holiday.branch_id.is_(None)) | (Holiday.branch_id == branch_id)
            )
        rows = (await self.session.execute(stmt)).scalars().all()
        return set(rows)

    async def resolve_holiday(self, company_id: uuid.UUID, branch_id: uuid.UUID | None, day: date) -> Holiday | None:
        """Return the *effective* Holiday row for branch/date per precedence."""
        # 1) branch
        if branch_id:
            stmt = select(Holiday).where(Holiday.company_id == company_id, Holiday.branch_id == branch_id, Holiday.date == day).limit(1)
            row = (await self.session.execute(stmt)).scalar_one_or_none()
            if row:
                return row
        # 2) company
        stmt = select(Holiday).where(Holiday.company_id == company_id, Holiday.scope == "company", Holiday.date == day).limit(1)
        row = (await self.session.execute(stmt)).scalar_one_or_none()
        if row:
            return row
        # 3) public
        stmt = select(Holiday).where(Holiday.company_id == company_id, Holiday.scope == "public", Holiday.date == day).limit(1)
        return (await self.session.execute(stmt)).scalar_one_or_none()
