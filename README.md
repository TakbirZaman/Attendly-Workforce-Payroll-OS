# Attendly — Unified HRMS SaaS Platform
### Smart Attendance, Leave & Payroll for Modern Workforces

> **Domain:** *.attendly.app | **Version:** 2.0 | **Tagline:** *Attendance that works. Payroll that pays. Leave that flows.*
> **Stack:** FastAPI • PostgreSQL 15+ (schema-per-tenant) • Redis • Celery • Flutter (Riverpod + Dio)

[![Python 3.11](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.139-009688.svg)](https://fastapi.tiangolo.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-13%20passed-brightgreen.svg)](tests/)

---

## Overview

**Attendly** is a multi-tenant HRMS SaaS platform that unifies:

| Module | Status | Description |
|--------|--------|-------------|
| **Attendance** | Phase 1 (existing) | Face recognition, geo-fenced check-in, branch management |
| **Leave** | Phase 2 (hardened) | Balance ledger, multi-level approvals, holiday-aware deductions |
| **Payroll** | Phase 2 (engine) | Strategy pattern per salary type, immutable runs, Celery chord |
| **Overtime** | Phase 2 (spec) | Configurable multipliers, caps, pre-approval |
| **Loans / Expenses** | Phase 2 (spec) | EMI amortization, reimbursement workflows |
| **Billing (SaaS)** | Phase 2 (spec) | Stripe + SSLCommerz/bKash, schema-per-tenant, dunning |
| **Mobile** | Phase 2 (spec) | 2 Flutter apps (Employee + HR) + shared core via Melos |
| **Analytics** | Phase 2 (spec) | Materialized views, Recharts dashboards |

> Architecture decision: **Modular FastAPI monolith** (pp/modules/<name>) with clean ports/adapters — extractable to microservices without rewrite. See [docs/01_ARCHITECTURE.md](docs/01_ARCHITECTURE.md).

---

## Quick Start

```bash
# 1. Clone
git clone https://github.com/TakbirZaman/Attendly-Workforce-Payroll-OS.git
cd Attendly-Workforce-Payroll-OS

# 2. Install
pip install -r requirements.txt

# 3. Configure (Postgres password admin123 for local dev)
cp .env.example .env
# Edit DATABASE_URL if needed

# 4. Migrate
python -m alembic upgrade head
# Creates: companies, employees, leave_* (0001, 0005, 0006)

# 5. Run API
uvicorn app.main:app --reload --port 8000
# Docs: http://localhost:8000/docs
# Health: http://localhost:8000/health

# 6. Test (no DB)
pytest tests/ -v
# 13/13 passed

# 7. E2E (real DB)
python e2e_test.py
python api_test.py
```

---

## Project Structure

```
.
+-- app/
¦   +-- main.py                 # FastAPI entry, exception handlers
¦   +-- core/
¦   ¦   +-- database.py         # Async SQLAlchemy + psycopg3
¦   ¦   +-- security.py         # JWT / CurrentUser stub
¦   ¦   +-- celery_app.py
¦   +-- modules/
¦       +-- company/            # Tenant-scoped company model
¦       +-- employee/           # Employee directory (FK target for leave)
¦       +-- leave/              # Hardened leave module (see below)
¦           +-- models/leave.py
¦           +-- schemas/leave.py
¦           +-- repository/leave_repository.py  # SELECT ... FOR UPDATE + advisory lock
¦           +-- service/leave_service.py        # Hexagonal ports, approval chain
¦           +-- api/leave_router.py
¦           +-- exceptions.py
¦           +-- ports.py                        # Attendance / Payroll / Notification ports
¦           +-- tasks.py                        # seed + accrual jobs
+-- alembic/
¦   +-- alembic.ini
¦   +-- env.py
¦   +-- versions/
¦       +-- 0001_create_companies.py
¦       +-- 0005_employee_management.py
¦       +-- 0006_create_leave_module.py
+-- tests/
¦   +-- test_leave_service.py   # 13 logic tests, in-memory fake repo
+-- docs/
¦   +-- 01_ARCHITECTURE.md      # System context, multi-tenancy, payroll/leave design
¦   +-- 02_DATABASE_SCHEMA.sql  # Control-plane + tenant schema DDL + materialized views
¦   +-- 05_REST_API_SPEC.md     # Full REST spec with roles & idempotency
¦   +-- 06_FLUTTER_STRUCTURE.md # Melos monorepo, offline-first, FCM topics
¦   +-- 07_SAAS_BILLING.md      # Gateway adapter, webhooks, dunning
¦   +-- MERGE_NOTES.md          # Merge & hardening log (14 bugs fixed)
¦   +-- engines/
¦       +-- 03_PAYROLL_ENGINE.py  # Pure payroll engine (Monthly/Hourly/Contract)
¦       +-- 04_LEAVE_ENGINE.py    # Pure leave balance & policy engine
+-- requirements.txt
+-- .env.example
+-- api_test.py
+-- e2e_test.py
```

---

## Architecture Highlights

### Multi-Tenancy — Schema-per-Tenant (Hybrid)
- **Default:** shared DB, isolated schema per tenant (SET search_path TO tenant_acme, public)
- **Enterprise opt-in:** dedicated DB via isolation_mode (see docs/01_ARCHITECTURE.md §2)
- Prevents cross-tenant leaks at the Postgres layer — no missing WHERE tenant_id.

### Leave Module — 14 Bugs Fixed
See [MERGE_NOTES_HARDENED.md](MERGE_NOTES_HARDENED.md) and [docs/MERGE_NOTES.md](docs/MERGE_NOTES.md):
- Approver resolution (NotImplementedError ? ApproverResolutionFailed 422)
- Concurrency: FOR UPDATE + pg_advisory_xact_lock on balance
- Attendance/Payroll/Notification ports wired (was silently no-op)
- Half-day on holiday/weekend rejected, max consecutive days enforced

### Payroll Engine — Pure & Replayable
- Strategy per SalaryType (Monthly pro-rated, Hourly by hours, Contract fixed)
- Immutable runs: payroll_run_items snapshotted, never mutated post-finalize
- Celery chord: one task per employee ? fan-in summary

---

## API

Base: https://api.attendly.app/v1 — see [docs/05_REST_API_SPEC.md](docs/05_REST_API_SPEC.md)

| Group | Example Endpoints |
|-------|-------------------|
| Leave | POST /leave/requests, POST /leave/requests/{id}/approve |
| Payroll | POST /payroll/runs/{id}/calculate, /payroll/payslips/me |
| Holidays | GET /holidays?branch_id=&year= |
| Overtime | GET /overtime/records?employee_id=&month= |
| Billing | POST /billing/subscribe, POST /billing/webhooks/{gateway} |

Error envelope: { "error": { "code": "INSUFFICIENT_LEAVE_BALANCE", "message": "..." } }

---

## Testing

```bash
pytest tests/test_leave_service.py -v       # 13 passed — no DB
pytest --cov=app --cov-report=html          # coverage (if pytest-cov installed)
python e2e_test.py                          # real Postgres: submit ? approve ? balance
python api_test.py                          # TestClient: seed, balances, apply, approve
```

---

## Deployment (AWS — docs/01_ARCHITECTURE.md §15)

```
Route53 (*.attendly.app) ? CloudFront ? ALB ? ECS Fargate (api / worker / beat)
                           ? RDS PostgreSQL (Multi-AZ + read replica for analytics)
                           ? ElastiCache Redis ? S3 (payslips, receipts) ? SES/SNS/FCM
```
- Secrets via AWS Secrets Manager, migrations as one-off ECS task pre-traffic.
- Observability: OpenTelemetry ? CloudWatch/X-Ray, JSON logs, payroll.audit stream (7y retention).

---

## Roadmap

- [x] Leave module hardened (14 fixes, 13 tests)
- [x] Payroll engine (pure, tested)
- [ ] Payroll ORM + Celery wiring + payslip PDF (WeasyPrint)
- [ ] Overtime nightly compute + payroll recompute
- [ ] Flutter packages/core + Employee/HR apps (Melos)
- [ ] SaaS billing Stripe/SSLCommerz adapters + dunning beat

---

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Takbir Zaman.
