"""Main FastAPI app and API composition root."""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.database import Base
# Register all SQLAlchemy models before Alembic metadata inspection.
import app.modules.company.models.company  # noqa: F401
import app.modules.attendance.models.attendance  # noqa: F401
import app.modules.payroll.models.payroll  # noqa: F401
import app.modules.employee.models.employee  # noqa: F401
import app.modules.leave.models.leave  # noqa: F401
from app.modules.auth.api.auth_router import router as auth_router
from app.modules.attendance.api.attendance_router import router as attendance_router
from app.modules.leave.api.leave_router import router as leave_router
from app.modules.payroll.api.payroll_router import router as payroll_router
from app.modules.leave.exceptions import LeaveDomainError

app = FastAPI(
    title="Attendly — Unified HRMS SaaS Platform",
    description="Multi-tenant workforce management with authentication and leave workflows.",
    version="2.1.0",
)

@app.exception_handler(LeaveDomainError)
async def leave_domain_handler(request: Request, exc: LeaveDomainError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

app.include_router(auth_router)
app.include_router(attendance_router)
app.include_router(leave_router)
app.include_router(payroll_router)

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/")
async def root():
    return {"message": "Attendly HRMS running", "platform": "Unified HRMS SaaS", "docs": "/docs"}
