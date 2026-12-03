"""Authentication endpoints for employee accounts."""
from __future__ import annotations

import hashlib
import hmac
import re

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import create_access_token
from app.modules.employee.models.employee import Employee

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class UserSummary(BaseModel):
    id: str
    company_id: str
    name: str
    email: str
    roles: list[str]


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = 28800
    user: UserSummary


def _verify_password(password: str, encoded: str | None) -> bool:
    if not encoded or "$" not in encoded:
        return False
    salt, digest = encoded.split("$", 1)
    try:
        expected = bytes.fromhex(digest)
        salt_bytes = bytes.fromhex(salt)
    except ValueError:
        return False
    actual = hashlib.scrypt(
        password.encode("utf-8"), salt=salt_bytes, n=2**14, r=8, p=1, dklen=len(expected)
    )
    return hmac.compare_digest(actual, expected)


@router.post("/login", response_model=LoginResponse)
async def login(payload: LoginRequest, session: AsyncSession = Depends(get_db_session)):
    email = payload.email.strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(status_code=400, detail="Invalid email address.")

    result = await session.execute(
        select(Employee).where(Employee.email == email, Employee.is_active.is_(True))
    )
    employee = result.scalar_one_or_none()
    if employee is None or not _verify_password(payload.password, employee.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    roles = list(employee.roles or [])
    if employee.role and employee.role not in roles:
        roles.append(employee.role)
    return LoginResponse(
        access_token=create_access_token(employee),
        user=UserSummary(
            id=str(employee.id),
            company_id=str(employee.company_id),
            name=employee.name,
            email=employee.email,
            roles=roles,
        ),
    )
