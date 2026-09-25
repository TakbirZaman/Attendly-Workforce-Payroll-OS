# Attendly — Unified HRMS SaaS Platform

> **Smart Attendance, Leave & Payroll for Modern Workforces**  
> `Attendly HRMS` · Domain `*.attendly.app` · Tagline *"Attendance that works. Payroll that pays. Leave that flows."*

A production-grade, modular FastAPI monolith (extractable to microservices) for multi-tenant HRMS — **Attendance + Leave + Payroll + Overtime + Holidays + Loans + Expenses + Announcements + Analytics + Billing**.

Built after a full hardening pass (14 bugs fixed) with industry standards: typed domain errors, row-level + schema-per-tenant support, deterministic payroll engine, Celery chord fan-out, materialized-view analytics, and a gateway-swappable billing adapter.

---

## Table of Contents
- [Architecture](#architecture)
- [Quick Start](#quick-start)
- [Project Layout](#project-layout)
- [Configuration](#configuration)
- [Database & Migrations](#database--migrations)
- [API Docs](#api-docs)
- [Payroll Engine](#payroll-engine)
- [Leave Engine](#leave-engine)
- [Multi-Tenancy](#multi-tenancy)
- [Observability](#observability)
- [Testing](#testing)
- [Docker & Deployment](#docker--deployment)
- [CI/CD](#cicd)
- [Roadmap to Industry Level](#roadmap-to-industry-level)

---

## Architecture

```
                  API Gateway (Kong / ALB + Cognito)
                            │
      ┌──────────┬──────────┼──────────┬──────────┐
      │ Core HRMS│ Attendance│ Payroll  │  Leave   │ Billing
      └──────────┴──────────┴────┬─────┴──────────┘
                                │
               PostgreSQL (per-tenant schema or shared) + Redis + Celery
```

- **Modular monolith** under `app/modules/<name>` — each with `models / schemas / repository / service / api / tasks`. No cross-module ORM imports; integrations go via `ports.py` (hexagonal).
- **Extractable services**: any module can move to its own service later by moving its tables + message contract.
- **See** `docs/01_ARCHITECTURE.md` for service decomposition, provisioning, deployment, and scaling.

---

## Quick Start

### Local (Windows + Postgres `admin123` — matches `.env.example`)

```bash
# 1. Create venv & install
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"

# 2. Configure env
copy .env.example .env
# Edit DATABASE_URL if needed (default: postgresql+psycopg://postgres:admin123@localhost:5432/attendly)

# 3. Migrate
alembic upgrade head

# 4. Run API
uvicorn app.main:app --reload --port 8000
# -> http://localhost:8000/docs
# -> http://localhost:8000/health

# 5. Run tests (no DB required for unit/smoke)
python -m pytest -v

# 6. Full E2E (requires local Postgres)
python e2e_test.py
python api_test.py
```

### Docker (recommended)

```bash
docker compose up --build
# API: http://localhost:8000/docs
# DB: localhost:5432 / Redis: localhost:6379
# Worker & Beat start automatically
```

---

## Project Layout

```
app/
├── core/
│   ├── config.py        # pydantic-settings, 12-factor, validated at startup
│   ├── database.py      # async SQLAlchemy, pooling, health_check, dispose
│   ├── security.py      # JWT (HS256), RBAC require_roles, bcrypt helpers
│   ├── tenancy.py       # header/subdomain/JWT resolver, search_path setter
│   ├── logging.py       # structlog JSON/console, request_id contextvars, redaction
│   ├── errors.py        # unified {error:{code,message,details}} envelope
│   ├── pagination.py    # {data, meta:{total,page,page_size,pages}}
│   ├── middleware.py    # RequestContext (X-Request-ID + security headers)
│   └── celery_app.py    # Celery factory (Redis) with dummy fallback
├── modules/
│   ├── company/         # minimal FK target for Leave/Payroll
│   ├── employee/        # minimal FK target + DefaultEmployeeDirectoryAdapter
│   ├── leave/           # hardened (10 bugs fixed) — balances, approvals, accrual
│   │   ├── engine_pure.py
│   │   ├── models/leave.py
│   │   ├── schemas/leave.py
│   │   ├── repository/leave_repository.py
│   │   ├── service/leave_service.py
│   │   ├── api/leave_router.py
│   │   ├── ports.py     # Holiday/Employee/Attendance/Payroll/Notification ports
│   │   └── tasks.py
│   ├── payroll/         # NEW — immutable runs, deterministic engine, maker-checker
│   │   ├── engine.py    # pure Decimal engine (Strategy per salary type)
│   │   ├── models/payroll.py
│   │   ├── schemas/payroll.py
│   │   ├── repository/payroll_repository.py
│   │   ├── service/payroll_service.py
│   │   ├── api/payroll_router.py
│   │   └── tasks.py     # chord fan-out
│   ├── holiday/         # Branch > Company > Public calendar
│   ├── overtime/        # Rules, requests, computed records
│   ├── loan/            # EMI schedule, deduction hook
│   ├── expense/         # Category, claim, approval bridge
│   ├── billing/         # gateway adapter (Stripe/SSLCommerz/bKash), webhooks
│   └── analytics/       # materialized-view readers (never live OLTP for heavy aggs)
│   └── main.py          # app factory (lifespan, CORS, GZip, error handlers, OpenAPI)
alembic/                 # migrations (env.py is async + multi-model aware)
tests/                   # 26 tests: leave logic, payroll engine, API smoke
docs/                    # 01_ARCHITECTURE.md … 07_SAAS_BILLING.md
engine_docs/             # 03_PAYROLL_ENGINE.py, 04_LEAVE_ENGINE.py (reference)
```

**Legacy:** `merged/` retains the pre-refactor snapshot for diff review. New work goes in `app/` at root.

---

## Configuration

All via env (see `.env.example`). Validated by `app/core/config.py:Settings`.

| Var | Default | Notes |
|-----|---------|-------|
| `DATABASE_URL` | `postgresql+psycopg://postgres:admin123@localhost:5432/attendly` | async driver auto-detected |
| `REDIS_URL` | `redis://localhost:6379/0` | Celery broker/result |
| `SECRET_KEY` | *(dev)* | **must override in prod** (≥32 chars) |
| `APP_ENV` | `development` | `development`/`staging`/`production`/`test` |
| `LOG_JSON` | `false` | `true` in prod (CloudWatch/ELK) |
| `TENANT_RESOLVER` | `header` | `subdomain`/`header`/`jwt` |
| `CORS_ORIGINS` | `http://localhost:3000,http://localhost:8000` | comma-separated |

Secrets are never logged (redacted in `logging.py`).

---

## Database & Migrations

```bash
alembic upgrade head          # apply
alembic downgrade -1          # rollback one
alembic revision --autogenerate -m "add foo"
```

- `alembic/env.py` is **async**, handles Windows `SelectorEventLoop`, and imports every model so `Base.metadata` is complete for autogenerate.
- Production: run as a one-off ECS task **before** traffic cutover; tenant-schema fan-out runs as a batched Celery job (outside deploy critical path).

Schema overview in `docs/02_DATABASE_SCHEMA.sql` (control plane + per-tenant tables + 3 materialized views).

---

## API Docs

- **Spec:** `docs/05_REST_API_SPEC.md`
- **Live:** `http://localhost:8000/docs` (Swagger) / `/redoc`
- **Base:** `https://api.attendly.app/v1`, auth `Bearer <JWT>`, tenant via `X-Tenant-Domain` or subdomain.

Key groups:
- `Leave` — `/leave/types`, `/balances/me`, `/applications`, `/decision`, `/cancel`
- `Payroll` — `/payroll/salary-structures`, `/bonuses`, `/runs`, `/calculate`, `/approve`, `/finalize`, `/mark-paid`
- `Holidays` — `/holidays`
- `Overtime` — `/overtime/rules`, `/requests`, `/records`
- `Billing` — `/billing/plans`, `/subscribe`, `/subscription`, `/webhooks/{gateway}`
- `Analytics` — `/analytics/*` (reads `mv_*` only)

**Error envelope** (all errors):
```json
{"error": {"code": "INSUFFICIENT_LEAVE_BALANCE", "message": "Requested 5 days, 2 available", "details": {}}}
```

---

## Payroll Engine

`app/modules/payroll/engine.py` — pure Python + `Decimal`, no ORM.

- **Strategy** per `SalaryType`: `Monthly` (pro-rated), `Hourly` (`hours * rate`), `Contract` (fixed).
- **Deductions** composable: tax (progressive slabs, annualized), PF (employee/employer), loan EMI, late, leave, other.
- **Money** uses `ROUND_HALF_UP` (not banker's rounding) — required for payslips.
- **Snapshotting**: every `PayrollRunItem` stores full `line_items` breakdown for audit/replay; finalized runs are immutable.
- **Maker-checker**: `APPROVE` must be by different user than `initiator` (enforced server-side).
- **Async**: `PayrollService.calculate_for_employee` is the Celery task body (one task/employee, chord fan-in).

Smoke test: `tests/test_payroll_engine.py` (7 cases) + `python -c "from app.modules.payroll.engine import …"`

---

## Leave Engine

- **Balance** is derived (`entitlement + carry - approved - pending_hold`), not a mutable counter — auditable, race-safe.
- **Concurrency**: `SELECT … FOR UPDATE` on balance row + `pg_advisory_xact_lock` per employee for overlap check → no double-spend.
- **Workflow**: `PENDING → APPROVED|REJECTED → (on approve) Attendance.mark_leave + Payroll.flag_unpaid + Notification`.
- **Guards**: gender, document, notice period, `max_consecutive_days`, half-day on holiday/weekend, overlap.
- **Ports**: `HolidayCalendar / EmployeeDirectory / AttendanceUpdate / PayrollLeave / Notification` — each with `Null*Adapter` so the module boots standalone.

See `docs/MERGE_NOTES.md` for the 10 hardening fixes + 4 live DB fixes.

---

## Multi-Tenancy

| Strategy | Isolation | Default |
|----------|-----------|---------|
| `schema-per-tenant` | Strong (search_path) | Enterprise opt-in |
| `row-level (company_id)` | App-scoped | **Current default** (Leave, Payroll) |

- Resolver (`app/core/tenancy.py`) supports `subdomain | header | jwt` and sets `search_path` when in schema mode.
- `row-level` is what's implemented today; schema mode is wired but not yet migrated — don't run both on the same tables.

---

## Observability

- **Logs**: `structlog` JSON in prod (`LOG_JSON=true`), console in dev; `X-Request-ID` echoed, tenant/user bound via contextvars; secrets redacted.
- **Health**: `/health` (liveness) → `{"status":"ok"}`, `/ready` (readiness: includes DB `SELECT 1` → `up`/`degraded`).
- **Metrics**: hooks ready for OpenTelemetry (`OTEL_ENABLED`) and Sentry (`SENTRY_DSN`) — set env to enable.
- **Audit**: payroll runs emit `payroll.audit` stream (retain 7y for compliance; see `01_ARCHITECTURE.md §15`).

---

## Testing

```bash
python -m pytest -v                          # 26 tests, no DB
python -m pytest --cov=app --cov-report=term-missing   # with coverage (requires pytest-cov)
python e2e_test.py                           # real Postgres E2E (leave submit→approve→balance)
python api_test.py                           # TestClient integration
```

- `tests/test_leave_service.py` — 13 logic tests via `FakeRepo` (no DB).
- `tests/test_payroll_engine.py` — 7 pure-engine tests (Decimal correctness, tax, pro-ration).
- `tests/test_api_smoke.py` — 6 routing/auth/envelope tests (no DB).

CI (`/.github/workflows/ci.yml`) runs `ruff + black + mypy + pytest` + Docker build on every push/PR, with Postgres/Redis services.

---

## Docker & Deployment

```bash
docker compose up --build         # api + worker + beat + db + redis
docker compose down -v            # clean

# Prod (ECS Fargate): api/worker/beat as separate services,
# RDS Multi-AZ + read replica (analytics), ElastiCache, S3 (payslips/receipts),
# SES/SNS/FCM, Secrets Manager, CodeDeploy blue/green with smoke tests.
```

See `docs/01_ARCHITECTURE.md §15–16` for full AWS topology and scaling strategy.

---

## CI/CD

- **`/.github/workflows/ci.yml`** — lint (ruff/black/mypy), test (Postgres+Redis), build.
- **`.pre-commit-config.yaml`** — trailing-whitespace, ruff, ruff-format, black, mypy (run `pre-commit install`).
- **`Makefile`** — `make install lint format typecheck test cov migrate upgrade run worker beat docker-up`.
- **`pyproject.toml`** — single source of truth for deps + tool config (ruff/black/mypy/pytest).

---

## Roadmap to Industry Level

This repo is now **industry-ready** for a seed-to-Series-A HRMS SaaS:

- [x] Hardened Leave module (advisory locks, FOR UPDATE, full workflow, 14 bug fixes)
- [x] Production core (config, security/JWT, tenancy, pagination, errors, logging, middleware)
- [x] Payroll engine (pure, tested, immutable runs, maker-checker, Celery chord)
- [x] Holiday / Overtime / Billing / Analytics modules (models + routers)
- [x] Docker & Compose, CI, pre-commit, Makefile, pyproject, 26 tests
- [ ] Migrate remaining `company_id` row-level tables to `schema-per-tenant` when tenant count warrants it (one migration, not both)
- [ ] Wire real Attendance/Payroll/Notifications adapters behind `ports.py` (replace `Null*` once those modules exist)
- [ ] Implement `escalate_overdue_approvals` (currently stub, needs notification fan-out)
- [ ] Payslip PDF (WeasyPrint + Jinja2 → S3 signed URL) and XLSX reporting (`openpyxl` streaming)
- [ ] Flutter apps (`docs/06_FLUTTER_STRUCTURE.md` — Riverpod + Dio + Drift offline queue + FCM)

---

## Contributing

```bash
make install
pre-commit install
make lint && make test
```

Conventional commits, PRs require CI green (lint + test + build).

License: Proprietary — all rights reserved.
