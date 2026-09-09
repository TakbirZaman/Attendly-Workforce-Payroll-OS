"""Stub for app.core.security"""
import uuid
from dataclasses import dataclass

@dataclass
class CurrentUser:
    company_id: uuid.UUID
    employee_id: uuid.UUID
    branch_id: uuid.UUID | None = None
    gender: str | None = None
    roles: list[str] | None = None

async def get_current_user():
    # In tests this is overridden via dependency_overrides; return dummy
    return CurrentUser(company_id=uuid.uuid4(), employee_id=uuid.uuid4())

def require_roles(*roles):
    async def _checker():
        return True
    return _checker
