# Attendly â€” HRMS Platform

Attendance, leave, and payroll in one place. I built this as a proper SaaS backend, not a demo CRUD.

What it does:
- Employee attendance with shifts and overtime
- Leave requests with approvals
- Payroll calculation and payslips
- Multi-tenant org setup with roles

Stack: FastAPI, PostgreSQL, Alembic, Redis, Docker

Run it:
```bash
cp .env.example .env
docker compose up --build
pytest -q
```
