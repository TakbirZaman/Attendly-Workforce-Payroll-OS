"""Main FastAPI app - imports all models so Base.metadata is complete."""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from app.core.database import Base
# Import all models to register with Base - critical for FK resolution (bug #3 fix)
import app.modules.company.models.company  # noqa: F401
import app.modules.employee.models.employee  # noqa: F401
import app.modules.leave.models.leave  # noqa: F401

from app.modules.leave.api.leave_router import router as leave_router
from app.modules.leave.exceptions import LeaveDomainError

app = FastAPI(
    title="Attendly — Unified HRMS SaaS Platform",
    description="Smart Attendance, Leave & Payroll for Modern Workforces | Modular Attendance + Leave + Payroll + Workforce Intelligence",
    version="2.0.0",
)

@app.exception_handler(LeaveDomainError)
async def leave_domain_handler(request: Request, exc: LeaveDomainError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

app.include_router(leave_router)

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/")
async def root():
    return {"message": "Attendly HRMS running", "platform": "Unified HRMS SaaS — Attendance, Leave & Payroll", "docs": "/docs"}
