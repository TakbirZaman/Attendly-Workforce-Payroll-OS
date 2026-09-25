-- =====================================================================
-- Smart Attendance & Payroll SaaS — Phase 2 Database Schema
-- PostgreSQL 15+
--
-- Layout:
--   * Runs inside a tenant schema (e.g. tenant_acme). The tenant resolver
--     (see 01_ARCHITECTURE.md §2) sets search_path before these execute.
--   * Control-plane tables (public schema) are marked explicitly.
--   * Assumes Phase 1 tables already exist in each tenant schema:
--       employees, branches, users, roles, attendance_records
--     Foreign keys reference employees.id / branches.id below.
-- =====================================================================

-- =========================
-- CONTROL PLANE (public schema, shared across all tenants)
-- =========================

CREATE TABLE public.tenants (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(255) NOT NULL,
    slug            VARCHAR(100) UNIQUE NOT NULL,
    schema_name     VARCHAR(100) UNIQUE NOT NULL,
    country_code    CHAR(2) NOT NULL,
    currency        CHAR(3) NOT NULL DEFAULT 'BDT',
    timezone        VARCHAR(64) NOT NULL DEFAULT 'Asia/Dhaka',
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','active','suspended','cancelled')),
    isolation_mode  VARCHAR(20) NOT NULL DEFAULT 'shared_schema'
                        CHECK (isolation_mode IN ('shared_schema','dedicated_db')),
    dedicated_dsn   TEXT,                       -- only set when isolation_mode = dedicated_db
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE public.tenant_domains (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    domain      VARCHAR(255) UNIQUE NOT NULL,
    is_primary  BOOLEAN NOT NULL DEFAULT false,
    verified_at TIMESTAMPTZ
);

CREATE TABLE public.subscription_plans (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code            VARCHAR(30) UNIQUE NOT NULL,   -- starter | professional | enterprise
    name            VARCHAR(100) NOT NULL,
    max_employees   INTEGER,                        -- NULL = unlimited
    price_monthly   NUMERIC(12,2) NOT NULL,
    price_yearly    NUMERIC(12,2) NOT NULL,
    features        JSONB NOT NULL DEFAULT '{}',     -- {"overtime": true, "loans": true, ...}
    is_active       BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE public.subscriptions (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    plan_id             UUID NOT NULL REFERENCES public.subscription_plans(id),
    status              VARCHAR(20) NOT NULL DEFAULT 'trialing'
                            CHECK (status IN ('trialing','active','past_due','suspended','cancelled')),
    billing_cycle       VARCHAR(10) NOT NULL DEFAULT 'monthly' CHECK (billing_cycle IN ('monthly','yearly')),
    gateway             VARCHAR(30) NOT NULL DEFAULT 'stripe',   -- stripe | sslcommerz | bkash
    gateway_customer_id VARCHAR(255),
    gateway_subscription_id VARCHAR(255),
    current_period_start TIMESTAMPTZ NOT NULL,
    current_period_end   TIMESTAMPTZ NOT NULL,
    cancel_at_period_end  BOOLEAN NOT NULL DEFAULT false,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_subscriptions_tenant ON public.subscriptions(tenant_id);
CREATE INDEX idx_subscriptions_period_end ON public.subscriptions(current_period_end);

CREATE TABLE public.invoices (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    subscription_id UUID NOT NULL REFERENCES public.subscriptions(id),
    invoice_number  VARCHAR(50) UNIQUE NOT NULL,
    amount_due      NUMERIC(12,2) NOT NULL,
    amount_paid     NUMERIC(12,2) NOT NULL DEFAULT 0,
    currency        CHAR(3) NOT NULL DEFAULT 'USD',
    status          VARCHAR(20) NOT NULL DEFAULT 'open'
                        CHECK (status IN ('open','paid','void','uncollectible')),
    period_start    DATE NOT NULL,
    period_end      DATE NOT NULL,
    pdf_url         TEXT,
    issued_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    paid_at         TIMESTAMPTZ
);

CREATE TABLE public.payments (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id      UUID NOT NULL REFERENCES public.invoices(id) ON DELETE CASCADE,
    gateway         VARCHAR(30) NOT NULL,
    gateway_payment_id VARCHAR(255) NOT NULL,
    amount          NUMERIC(12,2) NOT NULL,
    currency        CHAR(3) NOT NULL,
    status          VARCHAR(20) NOT NULL CHECK (status IN ('succeeded','failed','refunded','pending')),
    raw_payload     JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE public.usage_records (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    metric      VARCHAR(50) NOT NULL,      -- e.g. 'active_employees'
    value       NUMERIC(12,2) NOT NULL,
    period      DATE NOT NULL,             -- first-of-month marker
    UNIQUE(tenant_id, metric, period)
);

CREATE TABLE public.tenant_settings (
    tenant_id   UUID PRIMARY KEY REFERENCES public.tenants(id) ON DELETE CASCADE,
    settings    JSONB NOT NULL DEFAULT '{}'   -- payroll cycle, tax profile, OT rules, module flags
);


-- =====================================================================
-- TENANT SCHEMA TABLES (created per tenant, e.g. tenant_acme.*)
-- =====================================================================

-- -------------------------
-- 1. LEAVE MANAGEMENT
-- -------------------------

CREATE TABLE leave_types (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code                VARCHAR(20) UNIQUE NOT NULL,   -- CASUAL | SICK | ANNUAL | UNPAID | MATERNITY
    name                VARCHAR(100) NOT NULL,
    is_paid             BOOLEAN NOT NULL DEFAULT true,
    annual_entitlement_days NUMERIC(5,2) NOT NULL DEFAULT 0,
    accrual_policy      VARCHAR(20) NOT NULL DEFAULT 'fixed'
                            CHECK (accrual_policy IN ('fixed','monthly_accrual','none')),
    max_carry_forward_days  NUMERIC(5,2) NOT NULL DEFAULT 0,
    max_consecutive_days    INTEGER,
    requires_document       BOOLEAN NOT NULL DEFAULT false,
    document_required_after_days INTEGER,           -- e.g. Sick > 2 days needs a certificate
    gender_restriction      VARCHAR(10) CHECK (gender_restriction IN (NULL,'male','female')),
    is_active                BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE leave_balances (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    leave_type_id   UUID NOT NULL REFERENCES leave_types(id),
    year            INTEGER NOT NULL,
    entitled_days   NUMERIC(5,2) NOT NULL DEFAULT 0,
    carried_forward_days NUMERIC(5,2) NOT NULL DEFAULT 0,
    adjusted_days   NUMERIC(5,2) NOT NULL DEFAULT 0,   -- manual HR corrections
    UNIQUE(employee_id, leave_type_id, year)
);

CREATE TABLE leave_requests (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    leave_type_id   UUID NOT NULL REFERENCES leave_types(id),
    start_date      DATE NOT NULL,
    end_date        DATE NOT NULL,
    total_days      NUMERIC(5,2) NOT NULL,           -- excludes holidays/weekends, half-day aware
    is_half_day     BOOLEAN NOT NULL DEFAULT false,
    reason          TEXT,
    document_url    TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','approved','rejected','cancelled')),
    approval_request_id UUID,                          -- FK to approval_requests (below)
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at      TIMESTAMPTZ,
    decided_by      UUID REFERENCES employees(id),
    CHECK (end_date >= start_date)
);
CREATE INDEX idx_leave_requests_employee ON leave_requests(employee_id, status);
CREATE INDEX idx_leave_requests_dates ON leave_requests(start_date, end_date);

-- -------------------------
-- 2. HOLIDAY MANAGEMENT
-- -------------------------

CREATE TABLE holidays (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scope           VARCHAR(10) NOT NULL CHECK (scope IN ('public','company','branch')),
    branch_id       UUID REFERENCES branches(id) ON DELETE CASCADE,  -- required if scope='branch'
    date            DATE NOT NULL,
    name            VARCHAR(200) NOT NULL,
    is_paid         BOOLEAN NOT NULL DEFAULT true,
    recurring_yearly BOOLEAN NOT NULL DEFAULT false,
    CHECK (scope <> 'branch' OR branch_id IS NOT NULL)
);
CREATE INDEX idx_holidays_date ON holidays(date);
CREATE INDEX idx_holidays_branch ON holidays(branch_id, date);

-- -------------------------
-- 3. OVERTIME ENGINE
-- -------------------------

CREATE TABLE overtime_rules (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    rule_type               VARCHAR(10) NOT NULL CHECK (rule_type IN ('weekday','weekend','holiday')),
    multiplier              NUMERIC(4,2) NOT NULL DEFAULT 1.5,
    min_ot_minutes_threshold INTEGER NOT NULL DEFAULT 15,
    rounding                VARCHAR(15) NOT NULL DEFAULT 'nearest_15'
                                CHECK (rounding IN ('exact','nearest_15','nearest_30')),
    max_ot_hours_per_day    NUMERIC(4,2),
    max_ot_hours_per_month  NUMERIC(5,2),
    requires_pre_approval   BOOLEAN NOT NULL DEFAULT false,
    branch_id               UUID REFERENCES branches(id),   -- NULL = applies tenant-wide
    is_active               BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE overtime_requests (            -- pre-approval, when requires_pre_approval=true
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    date            DATE NOT NULL,
    planned_hours   NUMERIC(4,2) NOT NULL,
    reason          TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','approved','rejected')),
    approved_by     UUID REFERENCES employees(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE overtime_records (             -- computed, one row per employee per day with OT
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    date            DATE NOT NULL,
    rule_type       VARCHAR(10) NOT NULL,
    raw_minutes     INTEGER NOT NULL,
    payable_minutes INTEGER NOT NULL,        -- after rounding & caps
    multiplier      NUMERIC(4,2) NOT NULL,
    hourly_rate_snapshot NUMERIC(12,2) NOT NULL,
    amount          NUMERIC(12,2) NOT NULL,
    is_finalized    BOOLEAN NOT NULL DEFAULT false,  -- true once locked into a payroll run
    UNIQUE(employee_id, date)
);

-- -------------------------
-- 4. PAYROLL ENGINE
-- -------------------------

CREATE TABLE salary_structures (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    salary_type     VARCHAR(10) NOT NULL CHECK (salary_type IN ('monthly','hourly','contract')),
    basic_salary    NUMERIC(12,2) NOT NULL DEFAULT 0,
    hourly_rate     NUMERIC(10,2),                 -- for salary_type = hourly
    contract_amount NUMERIC(12,2),                 -- for salary_type = contract (fixed per period)
    allowances      JSONB NOT NULL DEFAULT '{}',   -- {"hra": 5000, "transport": 2000, "medical": 1500}
    pf_applicable   BOOLEAN NOT NULL DEFAULT true,
    pf_employee_pct NUMERIC(4,2) NOT NULL DEFAULT 8.0,
    pf_employer_pct NUMERIC(4,2) NOT NULL DEFAULT 8.0,
    effective_from  DATE NOT NULL,
    effective_to    DATE,                          -- NULL = current structure
    created_by      UUID REFERENCES employees(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_salary_structures_employee ON salary_structures(employee_id, effective_from);

CREATE TABLE tax_slabs (                            -- tenant's resolved tax profile, slab-based
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tax_profile_code VARCHAR(30) NOT NULL,           -- e.g. 'BD_FY2025_26_MALE'
    min_income      NUMERIC(14,2) NOT NULL,
    max_income      NUMERIC(14,2),                   -- NULL = no upper bound
    rate_pct        NUMERIC(5,2) NOT NULL,
    effective_year  INTEGER NOT NULL
);

CREATE TABLE bonuses (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    bonus_type      VARCHAR(20) NOT NULL CHECK (bonus_type IN ('ad_hoc','festival','performance')),
    amount          NUMERIC(12,2),
    percent_of_basic NUMERIC(5,2),                   -- for festival bonus, e.g. 100% of basic
    period          DATE NOT NULL,                   -- which payroll period this applies to
    reason          TEXT,
    approved_by     UUID REFERENCES employees(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE payroll_runs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    period_start        DATE NOT NULL,
    period_end          DATE NOT NULL,
    branch_id           UUID REFERENCES branches(id),   -- NULL = all branches
    status              VARCHAR(20) NOT NULL DEFAULT 'draft'
                            CHECK (status IN ('draft','calculating','calculated','under_review',
                                               'approved','finalized','paid','failed')),
    formula_version     VARCHAR(20) NOT NULL DEFAULT 'v1',
    config_snapshot     JSONB,                           -- resolved tenant payroll config used
    initiated_by        UUID NOT NULL REFERENCES employees(id),
    approved_by         UUID REFERENCES employees(id),
    finalized_at        TIMESTAMPTZ,
    paid_at             TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (approved_by IS NULL OR approved_by <> initiated_by)   -- maker-checker
);
CREATE INDEX idx_payroll_runs_period ON payroll_runs(period_start, period_end);

CREATE TABLE payroll_run_items (                      -- one row per employee per run (frozen snapshot)
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    payroll_run_id      UUID NOT NULL REFERENCES payroll_runs(id) ON DELETE CASCADE,
    employee_id         UUID NOT NULL REFERENCES employees(id),
    salary_type         VARCHAR(10) NOT NULL,
    paid_days           NUMERIC(5,2) NOT NULL,
    basic_salary        NUMERIC(12,2) NOT NULL,
    allowances_total     NUMERIC(12,2) NOT NULL DEFAULT 0,
    overtime_amount      NUMERIC(12,2) NOT NULL DEFAULT 0,
    bonus_amount          NUMERIC(12,2) NOT NULL DEFAULT 0,
    festival_bonus_amount NUMERIC(12,2) NOT NULL DEFAULT 0,
    gross_salary          NUMERIC(12,2) NOT NULL,
    tax_amount             NUMERIC(12,2) NOT NULL DEFAULT 0,
    pf_employee_amount      NUMERIC(12,2) NOT NULL DEFAULT 0,
    pf_employer_amount      NUMERIC(12,2) NOT NULL DEFAULT 0,
    loan_deduction           NUMERIC(12,2) NOT NULL DEFAULT 0,
    late_deduction            NUMERIC(12,2) NOT NULL DEFAULT 0,
    leave_deduction            NUMERIC(12,2) NOT NULL DEFAULT 0,
    other_deductions             NUMERIC(12,2) NOT NULL DEFAULT 0,
    total_deductions               NUMERIC(12,2) NOT NULL,
    net_pay                          NUMERIC(12,2) NOT NULL,
    line_items                        JSONB NOT NULL,   -- full itemized breakdown for payslip rendering
    payslip_pdf_url                    TEXT,
    UNIQUE(payroll_run_id, employee_id)
);
CREATE INDEX idx_payroll_items_employee ON payroll_run_items(employee_id);

-- -------------------------
-- 5. LOAN MANAGEMENT
-- -------------------------

CREATE TABLE loans (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id         UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    principal_amount    NUMERIC(12,2) NOT NULL,
    interest_rate_pct   NUMERIC(5,2) NOT NULL DEFAULT 0,
    tenure_months       INTEGER NOT NULL,
    emi_amount          NUMERIC(12,2) NOT NULL,
    disbursed_date      DATE NOT NULL,
    remaining_balance   NUMERIC(12,2) NOT NULL,
    status              VARCHAR(20) NOT NULL DEFAULT 'active'
                            CHECK (status IN ('pending_approval','active','closed','defaulted')),
    approved_by         UUID REFERENCES employees(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE loan_installments (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    loan_id         UUID NOT NULL REFERENCES loans(id) ON DELETE CASCADE,
    installment_no  INTEGER NOT NULL,
    due_period      DATE NOT NULL,
    emi_amount      NUMERIC(12,2) NOT NULL,
    principal_component NUMERIC(12,2) NOT NULL,
    interest_component  NUMERIC(12,2) NOT NULL,
    status          VARCHAR(15) NOT NULL DEFAULT 'due' CHECK (status IN ('due','paid','waived')),
    paid_via_payroll_run_id UUID REFERENCES payroll_runs(id),
    UNIQUE(loan_id, installment_no)
);

-- -------------------------
-- 6. EXPENSE MANAGEMENT
-- -------------------------

CREATE TABLE expense_categories (
    id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name    VARCHAR(100) UNIQUE NOT NULL,
    is_taxable BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE expense_claims (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    category_id     UUID NOT NULL REFERENCES expense_categories(id),
    amount          NUMERIC(12,2) NOT NULL,
    currency        CHAR(3) NOT NULL DEFAULT 'BDT',
    date_incurred   DATE NOT NULL,
    description     TEXT,
    receipt_url     TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'submitted'
                        CHECK (status IN ('submitted','manager_approved','finance_approved',
                                           'reimbursed','rejected')),
    approval_request_id UUID,
    reimbursed_via_payroll_run_id UUID REFERENCES payroll_runs(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_expense_claims_employee ON expense_claims(employee_id, status);

-- -------------------------
-- 7. SHARED APPROVAL WORKFLOW ENGINE (leave / expense / loan)
-- -------------------------

CREATE TABLE approval_chain_templates (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_type     VARCHAR(20) NOT NULL CHECK (entity_type IN ('leave','expense','loan')),
    branch_id       UUID REFERENCES branches(id),     -- NULL = tenant default
    department_id   UUID,
    steps           JSONB NOT NULL       -- [{"order":1,"approver_role":"manager"},{"order":2,"approver_role":"hr"}]
);

CREATE TABLE approval_requests (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_type     VARCHAR(20) NOT NULL CHECK (entity_type IN ('leave','expense','loan')),
    entity_id       UUID NOT NULL,
    requested_by    UUID NOT NULL REFERENCES employees(id),
    current_step    INTEGER NOT NULL DEFAULT 1,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','approved','rejected','cancelled')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE approval_steps (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    approval_request_id UUID NOT NULL REFERENCES approval_requests(id) ON DELETE CASCADE,
    step_order          INTEGER NOT NULL,
    approver_id          UUID REFERENCES employees(id),
    approver_role         VARCHAR(50),
    status                 VARCHAR(20) NOT NULL DEFAULT 'pending'
                                CHECK (status IN ('pending','approved','rejected','skipped')),
    comment                TEXT,
    acted_at               TIMESTAMPTZ,
    UNIQUE(approval_request_id, step_order)
);

-- -------------------------
-- 8. ANNOUNCEMENT SYSTEM
-- -------------------------

CREATE TABLE announcements (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title           VARCHAR(255) NOT NULL,
    body            TEXT NOT NULL,
    target_type     VARCHAR(15) NOT NULL CHECK (target_type IN ('all','branch','department','role')),
    target_id       UUID,                              -- branch_id / department_id / role_id, per target_type
    attachments     JSONB DEFAULT '[]',
    publish_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ,
    created_by      UUID NOT NULL REFERENCES employees(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE announcement_receipts (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    announcement_id     UUID NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
    employee_id         UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    delivered_at        TIMESTAMPTZ,
    read_at             TIMESTAMPTZ,
    UNIQUE(announcement_id, employee_id)
);

-- -------------------------
-- 9. HRMS LIFECYCLE
-- -------------------------

CREATE TABLE employee_lifecycle_events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    event_type      VARCHAR(20) NOT NULL
                        CHECK (event_type IN ('hired','confirmed','promoted','transferred',
                                               'incremented','resigned','terminated','rehired')),
    effective_date  DATE NOT NULL,
    metadata        JSONB DEFAULT '{}',
    created_by      UUID REFERENCES employees(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE promotion_history (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id         UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    from_designation     VARCHAR(150),
    to_designation         VARCHAR(150) NOT NULL,
    from_department         UUID,
    to_department             UUID,
    effective_date             DATE NOT NULL,
    approved_by                 UUID REFERENCES employees(id),
    created_at                   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE increment_history (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    from_salary     NUMERIC(12,2) NOT NULL,
    to_salary       NUMERIC(12,2) NOT NULL,
    percent_change  NUMERIC(6,2) NOT NULL,
    reason          TEXT,
    effective_date  DATE NOT NULL,
    approved_by     UUID REFERENCES employees(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE performance_reviews (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    reviewer_id     UUID NOT NULL REFERENCES employees(id),
    cycle           VARCHAR(20) NOT NULL,          -- e.g. '2026-H1'
    ratings         JSONB NOT NULL DEFAULT '{}',   -- {"communication":4,"quality":5,...}
    overall_score   NUMERIC(4,2),
    goals_next_cycle TEXT,
    status          VARCHAR(15) NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft','submitted','acknowledged','finalized')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(employee_id, cycle)
);

-- -------------------------
-- 10. ANALYTICS (materialized views — refreshed by Celery beat)
-- -------------------------

CREATE MATERIALIZED VIEW mv_attendance_daily_summary AS
SELECT
    a.branch_id,
    a.date,
    COUNT(*) FILTER (WHERE a.status = 'present') AS present_count,
    COUNT(*) FILTER (WHERE a.status = 'absent')  AS absent_count,
    COUNT(*) FILTER (WHERE a.status = 'late')    AS late_count,
    COUNT(*) FILTER (WHERE a.status = 'on_leave') AS on_leave_count
FROM attendance_records a
GROUP BY a.branch_id, a.date
WITH NO DATA;
CREATE UNIQUE INDEX idx_mv_attendance_daily ON mv_attendance_daily_summary(branch_id, date);

CREATE MATERIALIZED VIEW mv_payroll_cost_monthly AS
SELECT
    date_trunc('month', pr.period_start) AS month,
    pr.branch_id,
    SUM(pri.gross_salary)      AS total_gross,
    SUM(pri.overtime_amount)   AS total_overtime,
    SUM(pri.bonus_amount + pri.festival_bonus_amount) AS total_bonus,
    SUM(pri.total_deductions)  AS total_deductions,
    SUM(pri.net_pay)           AS total_net_pay,
    COUNT(DISTINCT pri.employee_id) AS employee_count
FROM payroll_runs pr
JOIN payroll_run_items pri ON pri.payroll_run_id = pr.id
WHERE pr.status IN ('finalized','paid')
GROUP BY date_trunc('month', pr.period_start), pr.branch_id
WITH NO DATA;
CREATE UNIQUE INDEX idx_mv_payroll_cost ON mv_payroll_cost_monthly(month, branch_id);

CREATE MATERIALIZED VIEW mv_department_headcount AS
SELECT department_id, branch_id, COUNT(*) AS headcount
FROM employees
WHERE status = 'active'
GROUP BY department_id, branch_id
WITH NO DATA;

-- Refresh pattern (run via Celery beat, nightly + post payroll-finalize):
--   REFRESH MATERIALIZED VIEW CONCURRENTLY mv_attendance_daily_summary;
--   REFRESH MATERIALIZED VIEW CONCURRENTLY mv_payroll_cost_monthly;
--   REFRESH MATERIALIZED VIEW CONCURRENTLY mv_department_headcount;
