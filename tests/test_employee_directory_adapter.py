from __future__ import annotations

import uuid

import pytest
from sqlalchemy.dialects import postgresql

from app.modules.leave.ports import DefaultEmployeeDirectoryAdapter


class _Result:
    def scalar_one_or_none(self):
        return None


class _Session:
    def __init__(self):
        self.statement = None

    async def execute(self, statement):
        self.statement = statement
        return _Result()


@pytest.mark.asyncio
async def test_reporting_manager_must_be_active_and_in_same_company():
    session = _Session()
    adapter = DefaultEmployeeDirectoryAdapter(session)

    result = await adapter.resolve_role(uuid.uuid4(), uuid.uuid4(), "reporting_manager")

    assert result is None
    sql = str(session.statement.compile(dialect=postgresql.dialect()))
    assert "company_id" in sql
    assert "is_active IS true" in sql
