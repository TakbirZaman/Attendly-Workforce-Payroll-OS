"""Main FastAPI application and module composition root."""
import os
from collections import defaultdict, deque
from time import monotonic

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import Base, get_db_session
import app.modules.company.models.company  # noqa: F401
import app.modules.attendance.models.attendance  # noqa: F401
import app.modules.employee.models.employee  # noqa: F401
import app.modules.leave.models.leave  # noqa: F401
import app.modules.payroll.models.payroll  # noqa: F401
import app.modules.notifications.models.notification  # noqa: F401

from app.modules.auth.api.auth_router import router as auth_router
from app.modules.attendance.api.attendance_router import router as attendance_router
from app.modules.leave.api.leave_router import router as leave_router
from app.modules.payroll.api.payroll_router import router as payroll_router
from app.modules.notifications.api.notification_router import router as notifications_router
from app.modules.leave.exceptions import LeaveDomainError

allowed_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]
if os.getenv("APP_ENV", "development") == "production" and (
    not allowed_origins or "*" in allowed_origins
):
    raise RuntimeError("Configure exact CORS_ORIGINS before production startup.")

app = FastAPI(
    title="Attendly — Unified HRMS SaaS Platform",
    description="Multi-tenant workforce management with employee authentication, attendance, leave and payroll.",
    version="2.2.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

@app.exception_handler(LeaveDomainError)
async def leave_domain_handler(request: Request, exc: LeaveDomainError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


# Per-process login throttle. Use a shared Redis-backed limiter when deploying
# multiple API workers/replicas.
_login_attempts: dict[str, deque] = defaultdict(deque)
@app.middleware("http")
async def limit_login_attempts(request: Request, call_next):
    if request.method == "POST" and request.url.path == "/api/v1/auth/login":
        key = request.client.host if request.client else "unknown"
        now = monotonic()
        attempts = _login_attempts[key]
        while attempts and now - attempts[0] > 900:
            attempts.popleft()
        if len(attempts) >= 10:
            return JSONResponse(status_code=429, content={"detail": "Too many login attempts. Try again later."})
        attempts.append(now)
    return await call_next(request)


app.include_router(auth_router)
app.include_router(attendance_router)
app.include_router(leave_router)
app.include_router(payroll_router)
app.include_router(notifications_router)


@app.get("/health")
async def health(session: AsyncSession = Depends(get_db_session)):
    try:
        await session.execute(text("SELECT 1"))
        return {"status": "ok"}
    except Exception:
        return JSONResponse(status_code=503, content={"status": "degraded"})


@app.get("/")
async def root():
    return {
        "message": "Attendly HRMS running",
        "platform": "Unified HRMS SaaS",
        "docs": "/docs",
    }
