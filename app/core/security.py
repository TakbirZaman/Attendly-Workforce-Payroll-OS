"""Authentication & authorization — production-grade JWT + RBAC.

- JWT creation / verification via `python-jose` (HS256, exp, iat, iss).
- `get_current_user` FastAPI dependency extracts and validates the Bearer token.
- `require_roles` enforces RBAC at router level (also usable as service-level check).
- Password hashing helpers (bcrypt via passlib) for local auth flows.
- `CurrentUser` dataclass is the identity passed through the app (company_id is tenant).

For OAuth2 flows, wire your IdP (Cognito / Auth0) by swapping `decode_token`
— the rest of the app stays on the `CurrentUser` contract.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt

try:
    from passlib.context import CryptContext

    pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
    _HAS_PASSLIB = True
except ImportError:
    pwd_context = None  # type: ignore[assignment]
    _HAS_PASSLIB = False

from app.core.config import settings

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class CurrentUser:
    """Authenticated identity — resolved from JWT on every request."""

    user_id: uuid.UUID
    company_id: uuid.UUID
    employee_id: uuid.UUID
    email: str | None = None
    branch_id: uuid.UUID | None = None
    gender: str | None = None
    roles: list[str] | None = None
    tenant_slug: str | None = None
    is_active: bool = True


# ── Password helpers ────────────────────────────────────────────────────

def hash_password(plain: str) -> str:
    if not _HAS_PASSLIB or pwd_context is None:
        raise RuntimeError("passlib not installed — install passlib[bcrypt] to use password hashing")
    return pwd_context.hash(plain)  # type: ignore[union-attr]


def verify_password(plain: str, hashed: str) -> bool:
    if not _HAS_PASSLIB or pwd_context is None:
        raise RuntimeError("passlib not installed — install passlib[bcrypt] to use password hashing")
    return pwd_context.verify(plain, hashed)  # type: ignore[union-attr]


# ── JWT helpers ─────────────────────────────────────────────────────────

def create_access_token(
    *,
    user_id: uuid.UUID | str,
    company_id: uuid.UUID | str,
    employee_id: uuid.UUID | str,
    email: str | None = None,
    roles: list[str] | None = None,
    expires_minutes: int | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=expires_minutes or settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": str(user_id),
        "company_id": str(company_id),
        "employee_id": str(employee_id),
        "email": email,
        "roles": roles or [],
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "iss": settings.APP_NAME,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(user_id: uuid.UUID | str) -> str:
    now = datetime.now(timezone.utc)
    exp = now + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {
        "sub": str(user_id),
        "type": "refresh",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "iss": settings.APP_NAME,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except JWTError as e:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(e))


# ── FastAPI dependencies ────────────────────────────────────────────────

async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> CurrentUser:
    """Extract and validate JWT. Raises 401 if missing/invalid/expired."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authentication token")

    try:
        payload = decode_token(credentials.credentials)
    except HTTPException as e:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid token: {e.detail}")

    try:
        user_id = uuid.UUID(payload["sub"])
        company_id = uuid.UUID(payload["company_id"])
        employee_id = uuid.UUID(payload["employee_id"])
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed token claims")

    # Optional: check token not revoked (Redis denylist) — hook here if needed
    return CurrentUser(
        user_id=user_id,
        company_id=company_id,
        employee_id=employee_id,
        email=payload.get("email"),
        branch_id=uuid.UUID(payload["branch_id"]) if payload.get("branch_id") else None,
        gender=payload.get("gender"),
        roles=payload.get("roles", []),
        tenant_slug=payload.get("tenant_slug"),
    )


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> CurrentUser | None:
    """Like get_current_user but returns None instead of 401 — for public routes."""
    if credentials is None or not credentials.credentials:
        return None
    try:
        return await get_current_user(credentials)
    except HTTPException:
        return None


def require_roles(*required: str):
    """Dependency that enforces at least one of the given roles.

    Usage:
        @router.post("/types", dependencies=[Depends(require_roles("company_admin", "hr_manager"))])
    """

    async def _checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        user_roles = set(user.roles or [])
        if not user_roles.intersection(required):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires one of roles: {', '.join(required)}",
            )
        return user

    return _checker


def require_active_user(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is deactivated")
    return user
