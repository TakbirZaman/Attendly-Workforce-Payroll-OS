"""JWT authentication and role authorization for the HRMS API."""
from __future__ import annotations
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db_session
from app.modules.employee.models.employee import Employee

bearer_scheme = HTTPBearer(auto_error=False)
JWT_ISSUER = "attendly"

@dataclass(frozen=True)
class CurrentUser:
    company_id: uuid.UUID
    employee_id: uuid.UUID
    branch_id: uuid.UUID | None = None
    gender: str | None = None
    roles: list[str] = field(default_factory=list)

def _jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET", "")
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError("JWT_SECRET must be configured with at least 32 random characters.")
    return secret

def create_access_token(employee: Employee, expires_minutes: int = 480) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({
        "sub": str(employee.id),
        "company_id": str(employee.company_id),
        "iat": now,
        "exp": now.timestamp() + expires_minutes * 60,
        "iss": JWT_ISSUER,
    }, _jwt_secret(), algorithm="HS256")

async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_db_session),
) -> CurrentUser:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Valid bearer authentication is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    token = credentials.credentials
    if not token or len(token) > 4096:
        raise unauthorized
    try:
        claims = jwt.decode(
            token, _jwt_secret(), algorithms=["HS256"], issuer=JWT_ISSUER,
            options={"require": ["sub", "company_id", "iat", "exp", "iss"]},
        )
        employee_id = uuid.UUID(claims["sub"])
        company_id = uuid.UUID(claims["company_id"])
    except (jwt.InvalidTokenError, ValueError, KeyError, RuntimeError):
        raise unauthorized
    result = await session.execute(select(Employee).where(
        Employee.id == employee_id,
        Employee.company_id == company_id,
        Employee.is_active.is_(True),
    ))
    employee = result.scalar_one_or_none()
    if employee is None:
        raise unauthorized
    roles = list(employee.roles or [])
    if employee.role and employee.role not in roles:
        roles.append(employee.role)
    return CurrentUser(
        company_id=employee.company_id, employee_id=employee.id,
        branch_id=employee.branch_id, gender=employee.gender, roles=roles,
    )

def require_roles(*roles: str):
    async def _checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not set(roles).intersection(user.roles):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions.")
        return user
    return _checker
