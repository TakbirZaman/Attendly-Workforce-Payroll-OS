# Attendly — Unified HRMS SaaS Platform
### Smart Attendance, Leave & Payroll for Modern Workforces
**Platform Architecture — Phase 2 Modules** | Version 2.0 | Brand: Attendly (`*.attendly.app`)

> **Title Decision:** Retains `Attendly` brand equity (already in tenant routing `acme.attendly.app`) while upgrading from generic "Smart Attendance & Payroll SaaS" to unified platform positioning that covers Attendance + Leave + Payroll + Workforce Operations.

---

## 1. System Context

Existing (Phase 1): Auth, Face Recognition, Attendance, Employee Management, Branch Management, Security.

Phase 2 adds financial and operational depth: Leave, Payroll, Overtime, Holidays, Loans, Expenses,
Announcements, Mobile Apps, Analytics, Subscription Billing, Multi-Tenancy, HRMS Lifecycle.

Payroll and Leave depend on Attendance data already produced by Phase 1. This document defines how
the new modules plug into that foundation without breaking tenant isolation or the existing service
boundaries.

```
                              ┌─────────────────────────────┐
                              │        API Gateway            │
                              │  (Kong / AWS ALB + Cognito)   │
                              └───────────────┬───────────────┘
                                              │
        ┌───────────────┬───────────────────┼───────────────────┬───────────────┐
        │               │                   │                   │               │
 ┌──────▼─────┐  ┌──────▼──────┐   ┌────────▼────────┐  ┌───────▼──────┐ ┌──────▼──────┐
 │  Core HRMS  │  │  Attendance │   │  Payroll Service │  │ Leave Service│ │ Billing Svc │
 │  (existing) │  │  (existing) │   │      (new)        │  │    (new)     │ │    (new)    │
 └──────┬─────┘  └──────┬──────┘   └────────┬────────┘  └───────┬──────┘ └──────┬──────┘
        │               │                   │                   │               │
        └───────────────┴─────────┬─────────┴───────────────────┴───────────────┘
                                  │
                    ┌─────────────▼─────────────┐
                    │   PostgreSQL (per-tenant    │
                    │   schema) + Redis + Celery  │
                    └─────────────────────────────┘
```

### Service decomposition (modular monolith → extractable services)

Ship Phase 2 as **modular FastAPI routers inside the existing monolith** (`app/modules/<name>`),
each with its own SQLAlchemy models, service layer, and Celery tasks. This keeps operational cost
low while preserving clean boundaries so any module (Payroll, Billing) can be extracted into its own
microservice later without a rewrite — only the module's own tables and a message contract move.

Module boundary rule: **no module imports another module's ORM models directly.** Cross-module reads
go through a thin internal service interface (`app/modules/payroll/integrations/attendance.py` calls
`AttendanceService.get_monthly_summary(employee_id, month)`), never raw joins across module schemas.
This is what makes later extraction to microservices mechanical instead of a rewrite.

---

## 2. Multi-Tenant SaaS Architecture

**Strategy: Hybrid — shared database, isolated schema per tenant (schema-per-tenant), with a shared
control-plane schema.**

| Approach | Isolation | Cost | Chosen? |
|---|---|---|---|
| Database-per-tenant | Highest | Highest (ops overhead scales linearly) | No — reserved for Enterprise plan tenants only (opt-in) |
| Schema-per-tenant | Strong | Moderate | **Yes — default for Starter/Professional** |
| Row-level (`tenant_id` column + RLS) | Weakest, cheapest | Lowest | Used only for control-plane tables (billing, tenant registry) |

### Why schema-per-tenant
- Postgres native isolation — a bug in a query can't leak cross-tenant rows (no missing `WHERE tenant_id=`).
- Backup/restore/export per tenant is trivial (`pg_dump --schema=tenant_acme`).
- Enterprise customers who demand dedicated infrastructure get promoted to database-per-tenant without
  changing application code — the connection resolver just points at a different DSN.
- Migrations run once per schema via a fan-out job (Alembic + a tenant loop), acceptable up to
  low thousands of tenants; beyond that, batch and rate-limit the migration runner.

### Control plane (shared, `public` schema)
```
public.tenants            -- tenant registry, plan, status, schema_name
public.tenant_domains     -- custom domain / subdomain mapping
public.subscription_plans
public.subscriptions
public.invoices
public.payments
public.tenant_settings    -- feature flags, module toggles per plan
```

### Tenant resolution (request lifecycle)
1. Request hits ALB → API Gateway resolves tenant from subdomain (`acme.attendly.app`) or custom domain
   (looked up in `tenant_domains`) or from JWT claim `tenant_id` for mobile/API clients.
2. FastAPI dependency `get_tenant_context()` sets Postgres `search_path` for the request's DB session:
   `SET search_path TO tenant_acme, public;`
3. All module queries execute against that `search_path` — zero per-query tenant filtering needed for
   tenant-schema tables, eliminating the #1 class of multi-tenant data leak bugs.
4. Redis keys and Celery task payloads are namespaced `tenant:{tenant_id}:...` regardless of DB strategy.

```python
# app/core/tenancy.py
from contextvars import ContextVar
from fastapi import Depends, Request, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_session_factory

current_tenant: ContextVar[str] = ContextVar("current_tenant", default=None)

async def resolve_tenant(request: Request) -> "Tenant":
    host = request.headers.get("x-tenant-domain") or request.url.hostname
    tenant = await TenantRegistry.resolve(host, jwt_claim=request.state.jwt.get("tenant_id"))
    if not tenant or tenant.status != "active":
        raise HTTPException(403, "Tenant not found or suspended")
    return tenant

async def get_tenant_db(tenant: "Tenant" = Depends(resolve_tenant)) -> AsyncSession:
    session_factory = get_session_factory()
    async with session_factory() as session:
        await session.execute(f'SET search_path TO "{tenant.schema_name}", public')
        current_tenant.set(tenant.id)
        yield session
```

### Tenant provisioning (on signup / plan purchase)
Celery task `provision_tenant(tenant_id)`:
1. `CREATE SCHEMA tenant_<slug>;`
2. Run Alembic migrations scoped to that schema (`alembic -x schema=tenant_<slug> upgrade head`).
3. Seed default data: leave types, holiday calendar (country-level), payroll config defaults, roles.
4. Create tenant admin user, send activation email.
5. Emit `tenant.provisioned` event → Billing service creates the initial subscription record.

### Tenant-level configuration
`tenant_settings` (control plane) stores per-tenant JSONB config: enabled modules (gated by plan),
payroll cycle (monthly/bi-weekly), currency, country tax profile, OT rules, working week, timezone.
Every module reads its config through `TenantConfigService.get("payroll.tax_profile")` with an
in-process + Redis cache (5 min TTL, invalidated on settings update).

---

## 3. Payroll Architecture

### Design principles
1. **Immutable payroll runs.** Once a payroll run is *finalized*, its computed line items are frozen
   (snapshotted) into `payroll_run_items`. Later attendance corrections never silently change a past
   payslip — they generate an adjustment in the *next* run. This is a hard compliance requirement for
   any payroll system.
2. **Deterministic, replayable calculation.** Given the same inputs (attendance, leave, config version),
   the formula engine must produce identical output. Every run stores the `formula_version` and the
   resolved config snapshot used, so a payslip can be audited/reproduced months later.
3. **Pluggable formula strategy per salary type** (Monthly / Hourly / Contract) via the Strategy pattern
   — see `03_PAYROLL_ENGINE.py`.
4. **Async, queued computation.** Payroll for a branch/tenant is computed as a Celery chord (one task
   per employee, fan-in to a summary), never inline in an HTTP request.

### Payroll run lifecycle (state machine)
```
DRAFT → CALCULATING → CALCULATED → UNDER_REVIEW → APPROVED → FINALIZED → PAID
                 │                        │
                 └──────► FAILED ◄────────┘ (any step can fail → retry from DRAFT)
```

| State | Trigger | Who |
|---|---|---|
| DRAFT | HR clicks "Run Payroll" for period | HR/Payroll Admin |
| CALCULATING | Celery chord dispatched, one task/employee | System |
| CALCULATED | All employee tasks complete | System |
| UNDER_REVIEW | HR reviews exceptions (negative net pay, missing attendance) | HR |
| APPROVED | HR/Finance approves | HR/Finance Manager (maker-checker) |
| FINALIZED | Line items snapshotted, payslips generated, immutable | System |
| PAID | Bank file / disbursement confirmed | Finance |

**Maker-checker control**: the user who clicks APPROVE cannot be the same user who initiated the run,
enforced at the service layer, not just UI — this is a standard payroll audit requirement.

### Calculation pipeline (per employee, per period)
```
1. Load attendance summary (present days, late minutes, absent days) — from Attendance module
2. Load approved leave for period, split Paid vs Unpaid — from Leave module
3. Resolve salary structure (Basic / Allowances / Salary Type) — from Employee module
4. Compute Gross:
     Basic (pro-rated by paid days if mid-cycle joiner/leaver)
   + Fixed Allowances (HRA, Transport, Medical — tenant-configurable components)
   + Overtime pay (from Overtime Engine)
   + Bonus (ad-hoc, from Bonus table)
   + Festival Bonus (scheduled, config-driven, usually % of Basic)
5. Compute Deductions:
   - Tax (per tenant's tax profile — slab-based, see engine)
   - Provident Fund (employee + employer split, % of Basic, capped)
   - Loan EMI (from Loan Management, current installment)
   - Late Deduction (late-minutes threshold → % or fixed per Attendance policy)
   - Leave Deduction (unpaid leave days × per-day rate)
   - Other ad-hoc deductions
6. Net Pay = Gross − Deductions
7. Persist PayrollRunItem (snapshot every component as a line, not just totals — required for
   payslip transparency and dispute resolution)
```

See `03_PAYROLL_ENGINE.py` for the concrete implementation.

### Payslip PDF & reports
- Payslip PDF generated with WeasyPrint (HTML/CSS → PDF) from a Jinja2 template per tenant (allows
  tenant branding/logo). Rendered async via Celery, stored in S3 (`s3://tenant-payroll/{tenant}/{run_id}/{employee_id}.pdf`),
  signed URL served to the app.
- Payroll reports (CSV/XLSX) via a reporting endpoint that streams from `payroll_run_items` with
  filters (branch, department, date range) — implemented with `openpyxl` for XLSX and server-side
  cursor pagination for large tenants (avoid loading full dataset into memory).

---

## 4. Leave Engine

### Leave types (tenant-configurable, five seeded defaults)
`Casual`, `Sick`, `Annual`, `Unpaid`, `Maternity` — each a row in `leave_types` with: accrual policy
(fixed/monthly-accrual/none), annual entitlement, carry-forward rules, max consecutive days, requires
document (e.g., medical certificate for Sick > 2 days), gender restriction (Maternity), paid/unpaid flag.

### Workflow (state machine)
```
Employee submits request → PENDING
   → HR/Manager reviews → APPROVED | REJECTED
   → on APPROVED: Attendance module updated (days marked "On Leave", excluded from absent/late calc)
   → on APPROVED (Unpaid): flagged for Payroll's Leave Deduction calculation
   → Employee can CANCEL while PENDING or APPROVED-but-future-dated (triggers re-approval if partially consumed)
```

Balance is computed, not stored as a single mutable counter: `leave_balance = entitlement +
carry_forward − sum(approved_leave_days) − sum(pending_leave_days as provisional hold)`. This makes
the balance auditable and avoids race conditions from concurrent requests double-spending balance
(enforced additionally by a DB-level check constraint + `SELECT ... FOR UPDATE` on the balance query
inside the approval transaction).

See `04_LEAVE_ENGINE.py`.

### Integration points
- **→ Attendance**: on approval, `AttendanceService.mark_leave(employee_id, date_range, leave_type)`.
- **→ Payroll**: unpaid leave days feed `LeaveDeductionCalculator` in the payroll engine.
- **→ Notifications**: push notification to approver on submission, to employee on decision.

---

## 5. Overtime Engine

Configurable per tenant via `overtime_rules`:
```
rule_type: WEEKDAY | WEEKEND | HOLIDAY
multiplier: e.g. 1.5x weekday, 2.0x weekend, 2.5x holiday
min_ot_minutes_threshold: e.g. only count OT after 15 min past shift end
rounding: NEAREST_15 | NEAREST_30 | EXACT
max_ot_hours_per_day / per_month: caps, excess flagged for HR approval
requires_pre_approval: bool — if true, OT hours worked without a pre-approved OT request are excluded
```
Computed nightly (Celery beat) from Attendance check-in/out deltas against the employee's shift, and
again at payroll-run time as the authoritative source (payroll never trusts a cached daily figure
without recomputation against final attendance).

---

## 6. Holiday Management

Three layers, resolved by precedence **Branch > Company > Public** (a branch holiday overrides a
company working day; a company holiday overrides a public working day; public holidays are the
country-level base calendar, seeded per tenant's country at provisioning time).

```
holidays (id, tenant scope implicit via schema, scope ENUM[public,company,branch],
          branch_id NULLABLE, date, name, is_paid, recurring_yearly BOOL)
```
Effective calendar for a branch/date = `resolve_holiday(branch_id, date)` — checked by both
Attendance (is this day exempt from absence?) and Payroll/Overtime (Holiday OT multiplier).

---

## 7. Loan Management

```
Loan (employee, principal, interest_rate, tenure_months, disbursed_date, status)
  → generates LoanInstallment[] (EMI schedule, computed via standard amortization formula)
  → each Payroll run's Loan Deduction pulls the *next due, unpaid* installment
  → on successful payroll finalization, installment marked PAID, remaining_balance decremented
  → early settlement / foreclosure supported (recomputes remaining schedule)
```
EMI formula: `EMI = P × r × (1+r)^n / ((1+r)^n − 1)` where `r` = monthly interest rate, `n` = tenure.
For zero-interest employee loans (common for salary advances), EMI is simply `P / n`.

---

## 8. Expense Management

```
ExpenseClaim (employee, category, amount, currency, receipt_url[S3], date_incurred, description)
  → status: SUBMITTED → MANAGER_APPROVED → FINANCE_APPROVED → REIMBURSED | REJECTED
  → REIMBURSED claims feed into the next payroll run as a positive "Reimbursement" line item
    (not taxed, not part of Gross-for-tax-purposes; tenant tax profile decides taxability)
```
Multi-level approval reuses the same generic `ApprovalWorkflow` engine as Leave (see §9) — one
workflow engine, multiple entity types, to avoid duplicating approval-chain logic per module.

---

## 9. Shared Approval Workflow Engine

Leave, Expense, and Loan approvals share one polymorphic engine instead of three bespoke ones:

```
ApprovalRequest(id, tenant, entity_type ENUM[leave,expense,loan], entity_id, current_step, status)
ApprovalStep(request_id, step_order, approver_role/approver_id, status, acted_at, comment)
ApprovalChainTemplate(entity_type, department/branch scope, ordered approver roles)
```
Adding a new approvable entity type later (e.g., asset requests) means registering an entity type +
chain template — zero new workflow code.

---

## 10. Announcement System

```
Announcement (title, body, target: ALL|BRANCH|DEPARTMENT|ROLE, publish_at, expires_at, attachments[])
  → on publish (Celery beat scans due announcements): fan-out push via FCM/APNs (see §11) +
    in-app notification row per targeted employee (for read-receipt tracking) + optional email digest
```

---

## 11. Mobile Architecture

Two Flutter apps (Employee, HR) sharing one core package to avoid duplicated business logic:

```
Monorepo (melos-managed):
  packages/core        -- shared: API client (Dio), models, auth, secure storage, theming
  apps/employee_app     -- attendance check-in (camera+geo), salary slip, leave, notifications
  apps/hr_app            -- approvals inbox, employee monitoring, reports, admin actions
```

- **State management**: Riverpod (testable, compile-safe DI, good for the shared `core` package).
- **Networking**: Dio + interceptors for JWT refresh, tenant-header injection, retry/backoff.
- **Offline-first for attendance**: check-in/out queued locally (Drift/SQLite) when offline, synced
  via a background worker (WorkManager/BGTaskScheduler) — critical for field/factory staff with poor
  connectivity; face-recognition capture happens on-device, upload is what queues.
- **Push**: Firebase Cloud Messaging for Android + cross-platform, APNs via FCM for iOS. Topic-based
  subscription (`tenant_{id}_branch_{id}`) so Announcement fan-out is a single FCM topic publish, not
  N individual sends.
- **Salary slip**: fetched as a signed S3 URL, rendered in an in-app PDF viewer (`syncfusion_flutter_pdfviewer`
  or `flutter_pdfview`), never displayed via a raw WebView loading the S3 link directly (keeps the
  signed URL from being cached in system browser history).

Full folder structure in `06_FLUTTER_STRUCTURE.md`.

---

## 12. Analytics Dashboard

- **Query path**: analytics never queries live OLTP tables directly for heavy aggregations. A nightly
  Celery job materializes summary tables per tenant schema:
  `mv_attendance_daily_summary`, `mv_payroll_cost_monthly`, `mv_department_headcount`,
  `mv_employee_performance_scores` (Postgres materialized views, `REFRESH CONCURRENTLY` nightly + on
  payroll finalization).
- **API**: `/analytics/*` endpoints read only from these materialized views — fast, predictable load,
  isolates the OLTP path from dashboard traffic spikes.
- **Charts** (frontend, Recharts via Shadcn charts): Attendance Trends (line, daily/weekly/monthly),
  Payroll Cost Trends (stacked area — basic/OT/bonus/deductions), Department Analysis (bar, headcount
  & cost per department), Employee Performance Metrics (radar/scorecard from `performance_reviews`).

---

## 13. SaaS Subscription Billing Architecture

### Plans (control-plane `subscription_plans`)
| Plan | Employees | Modules | Support |
|---|---|---|---|
| Starter | up to 25 | Attendance, Leave, basic Payroll | Email |
| Professional | up to 250 | + Overtime, Loans, Expenses, Analytics | Priority |
| Enterprise | unlimited | + Multi-branch consolidation, custom tax profiles, SSO, dedicated DB option | Dedicated CSM |

### Billing flow
```
Tenant selects plan → Stripe Checkout (or local gateway e.g. SSLCommerz/bKash for BD market)
  → webhook `checkout.session.completed` → create Subscription (status=active, current_period_end)
  → Celery beat daily: scan subscriptions expiring in 3 days → dunning email
  → on renewal payment webhook → extend current_period_end, generate Invoice (PDF via same
    WeasyPrint pipeline as payslips), record Payment
  → on payment failure → grace period (configurable, default 7 days) → auto-downgrade/suspend tenant
    (status=suspended blocks non-billing API routes via the tenant resolver in §2)
```
Stripe is the recommended processor for card billing (SCA-compliant, handles PCI scope entirely —
**card numbers never touch our backend**, only Stripe tokens/customer IDs are stored). For local BD
payment rails (bKash/Nagad/SSLCommerz), same webhook-driven pattern with a provider adapter interface
(`PaymentGateway.create_checkout()`, `.verify_webhook()`) so gateways are swappable per tenant region.

### Metering (for usage-based upsell, e.g., per-employee overage)
`usage_records (tenant_id, metric, value, period)` incremented on employee creation/activation;
Celery beat monthly job compares metered usage against plan limits, creates overage line items on the
next invoice.

---

## 14. HRMS Lifecycle Features

```
EmployeeLifecycleEvent (employee, event_type ENUM[hired,confirmed,promoted,transferred,
                          incremented,resigned,terminated,rehired], effective_date, metadata JSONB)
PromotionHistory (employee, from_designation, to_designation, from_department, to_department, date, approved_by)
IncrementHistory (employee, from_salary, to_salary, percent_change, reason, effective_date, approved_by)
PerformanceReview (employee, reviewer, cycle e.g. "2026-H1", ratings JSONB per competency,
                    overall_score, goals_next_cycle, status)
```
Increment/Promotion records are the audit trail Payroll reads from when resolving "current salary
structure as of period X" — salary is never a single mutable field on `employees`; it's derived as
`latest IncrementHistory.to_salary as of period start` (same immutability principle as payroll runs).

---

## 15. Deployment Strategy (AWS)

```
Route53 (*.attendly.app + custom domains) → CloudFront (static Next.js assets, S3 origin for uploads)
                                           → ALB → ECS Fargate services:
                                                     - api (FastAPI, autoscaled)
                                                     - worker (Celery, autoscaled on queue depth)
                                                     - beat (Celery beat, 1 replica)
                                           → RDS PostgreSQL (Multi-AZ, read replica for analytics/reporting)
                                           → ElastiCache Redis (Celery broker + cache + session)
                                           → S3 (payslips, receipts, face-embeddings assets, exports)
                                           → SES (email) / SNS (SMS) / FCM (push, direct from workers)
```
- **CI/CD**: GitHub Actions → build Docker images → push ECR → deploy via ECS blue/green (CodeDeploy)
  with automated smoke tests against `/health` and a synthetic payroll-calc dry-run before traffic cutover.
- **Secrets**: AWS Secrets Manager (DB creds, Stripe keys, FCM keys) injected as ECS task env at
  runtime — never baked into images.
- **Migrations**: run as a one-off ECS task (`alembic upgrade head`) in the deploy pipeline *before*
  the new task definition receives traffic; tenant-schema fan-out migrations run as a separate batched
  Celery job (not part of the deploy critical path, so onboarding one slow tenant doesn't block a release).
- **Observability**: OpenTelemetry → CloudWatch/X-Ray or Grafana Cloud; structured JSON logs; payroll
  runs emit a dedicated audit log stream (`payroll.audit`) retained 7 years for compliance.

## 16. Scaling Strategy

| Concern | Strategy |
|---|---|
| API traffic | ECS Fargate horizontal autoscale on CPU + request count; stateless API (JWT, no server session) |
| Payroll compute spikes (month-end) | Celery worker pool autoscales on SQS/Redis queue depth; payroll fanned out per-employee task so 1 tenant's 5,000-employee run parallelizes across many workers instead of one long serial job |
| Face recognition inference | Kept in existing Phase-1 service; if GPU-bound, scale via a separate ECS service with GPU instances, decoupled from the API tier |
| Read-heavy analytics | Dedicated RDS read replica; materialized views (§12) absorb dashboard load off OLTP primary |
| Multi-tenant DB growth | Schema-per-tenant keeps per-tenant table sizes small (fast indexes, fast backups); Enterprise tenants graduate to dedicated RDS instance when schema size / IOPS exceeds threshold (automated alert, manual promotion runbook) |
| Hot Redis keys (tenant leave-balance locks) | Redis Cluster mode once single-node throughput becomes the bottleneck; keys already namespaced per tenant so resharding is transparent |
| Global expansion | Region-per-deployment (separate AWS region stacks) rather than one global DB — keeps data residency compliance (GDPR-style requirements) simple; control-plane billing can stay centralized or regionalized depending on contract requirements |

