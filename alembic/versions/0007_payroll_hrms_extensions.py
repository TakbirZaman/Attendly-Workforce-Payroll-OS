"""Payroll + HRMS extensions: payroll runs, attendance, notifications, schema-per-tenant helper.

Revision ID: 0007_payroll_hrms_extensions
Revises: 0006_create_leave_module
Create Date: 2026-09-25
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007_payroll_hrms_extensions"
down_revision = "0006_create_leave_module"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── Enums ─────────────────────────────────────────────────────────
    salary_type_enum = postgresql.ENUM("monthly", "hourly", "contract", name="salary_type_enum", create_type=False)
    payroll_status_enum = postgresql.ENUM(
        "draft", "calculating", "calculated", "under_review", "approved", "finalized", "paid", "failed",
        name="payroll_run_status_enum", create_type=False
    )
    # Create enums if not exists
    for enum_name, values in [
        ("salary_type_enum", ["monthly", "hourly", "contract"]),
        ("payroll_run_status_enum", ["draft", "calculating", "calculated", "under_review", "approved", "finalized", "paid", "failed"]),
    ]:
        op.execute(sa.text(f"DO $$ BEGIN CREATE TYPE {enum_name} AS ENUM ({', '.join(repr(v) for v in values)}); EXCEPTION WHEN duplicate_object THEN null; END $$;"))

    salary_type = postgresql.ENUM("monthly", "hourly", "contract", name="salary_type_enum", create_type=False)
    payroll_status = postgresql.ENUM(
        "draft", "calculating", "calculated", "under_review", "approved", "finalized", "paid", "failed",
        name="payroll_run_status_enum", create_type=False
    )

    # ── Salary structures ─────────────────────────────────────────────
    op.create_table(
        "salary_structures",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("salary_type", salary_type, nullable=False),
        sa.Column("basic_salary", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("hourly_rate", sa.Numeric(10, 2), nullable=True),
        sa.Column("contract_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("allowances", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("pf_applicable", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("pf_employee_pct", sa.Numeric(4, 2), nullable=False, server_default="8.0"),
        sa.Column("pf_employer_pct", sa.Numeric(4, 2), nullable=False, server_default="8.0"),
        sa.Column("effective_from", sa.Date, nullable=False),
        sa.Column("effective_to", sa.Date, nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("company_id", "employee_id", "effective_from", name="uq_salary_emp_effective"),
    )

    # ── Tax slabs ─────────────────────────────────────────────────────
    op.create_table(
        "tax_slabs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("tax_profile_code", sa.String(30), nullable=False, index=True),
        sa.Column("min_income", sa.Numeric(14, 2), nullable=False),
        sa.Column("max_income", sa.Numeric(14, 2), nullable=True),
        sa.Column("rate_pct", sa.Numeric(5, 2), nullable=False),
        sa.Column("effective_year", sa.Integer, nullable=False),
    )

    # ── Bonuses ───────────────────────────────────────────────────────
    op.create_table(
        "bonuses",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("bonus_type", sa.String(20), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("percent_of_basic", sa.Numeric(5, 2), nullable=True),
        sa.Column("period", sa.Date, nullable=False),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # ── Payroll runs ──────────────────────────────────────────────────
    op.create_table(
        "payroll_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("period_start", sa.Date, nullable=False),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", payroll_status, nullable=False, server_default="draft"),
        sa.Column("formula_version", sa.String(20), nullable=False, server_default="v1"),
        sa.Column("config_snapshot", postgresql.JSONB, nullable=True),
        sa.Column("initiated_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("period_end >= period_start", name="ck_payroll_period_order"),
    )
    op.create_index("ix_payroll_runs_status", "payroll_runs", ["status"])

    # ── Payroll run items ─────────────────────────────────────────────
    op.create_table(
        "payroll_run_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("payroll_run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("payroll_runs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("salary_type", sa.String(10), nullable=False),
        sa.Column("paid_days", sa.Numeric(5, 2), nullable=False),
        sa.Column("basic_salary", sa.Numeric(12, 2), nullable=False),
        sa.Column("allowances_total", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("overtime_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("bonus_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("festival_bonus_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("gross_salary", sa.Numeric(12, 2), nullable=False),
        sa.Column("tax_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("pf_employee_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("pf_employer_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("loan_deduction", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("late_deduction", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("leave_deduction", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("other_deductions", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("total_deductions", sa.Numeric(12, 2), nullable=False),
        sa.Column("net_pay", sa.Numeric(12, 2), nullable=False),
        sa.Column("line_items", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("payslip_pdf_url", sa.Text, nullable=True),
        sa.UniqueConstraint("payroll_run_id", "employee_id", name="uq_payroll_run_employee"),
    )

    # ── Holidays (if not already by earlier migration) ────────────────
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS holidays (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            scope VARCHAR(10) NOT NULL CHECK (scope IN ('public','company','branch')),
            branch_id UUID,
            date DATE NOT NULL,
            name VARCHAR(200) NOT NULL,
            is_paid BOOLEAN NOT NULL DEFAULT true,
            recurring_yearly BOOLEAN NOT NULL DEFAULT false,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (scope <> 'branch' OR branch_id IS NOT NULL)
        );
        CREATE INDEX IF NOT EXISTS ix_holidays_company_date ON holidays(company_id, date);
    """))

    # ── Attendance records ────────────────────────────────────────────
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS attendance_records (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            employee_id UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
            branch_id UUID,
            date DATE NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'present',
            check_in TIMESTAMPTZ, check_out TIMESTAMPTZ,
            late_minutes INT,
            source VARCHAR(20) NOT NULL DEFAULT 'system',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE(company_id, employee_id, date)
        );
        CREATE INDEX IF NOT EXISTS ix_attendance_company_employee_date ON attendance_records(company_id, employee_id, date);
    """))

    # ── Overtime tables ───────────────────────────────────────────────
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS overtime_rules (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            rule_type VARCHAR(10) NOT NULL CHECK (rule_type IN ('weekday','weekend','holiday')),
            multiplier NUMERIC(4,2) NOT NULL DEFAULT 1.5,
            min_ot_minutes_threshold INT NOT NULL DEFAULT 15,
            rounding VARCHAR(15) NOT NULL DEFAULT 'nearest_15',
            max_ot_hours_per_day NUMERIC(4,2),
            max_ot_hours_per_month NUMERIC(5,2),
            requires_pre_approval BOOLEAN NOT NULL DEFAULT false,
            branch_id UUID, is_active BOOLEAN NOT NULL DEFAULT true
        );
        CREATE TABLE IF NOT EXISTS overtime_records (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            employee_id UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
            date DATE NOT NULL, rule_type VARCHAR(10) NOT NULL,
            raw_minutes INT NOT NULL, payable_minutes INT NOT NULL,
            multiplier NUMERIC(4,2) NOT NULL, hourly_rate_snapshot NUMERIC(12,2) NOT NULL,
            amount NUMERIC(12,2) NOT NULL, is_finalized BOOLEAN NOT NULL DEFAULT false,
            UNIQUE(employee_id, date)
        );
        CREATE TABLE IF NOT EXISTS overtime_requests (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            employee_id UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
            date DATE NOT NULL, planned_hours NUMERIC(4,2) NOT NULL,
            reason TEXT, status VARCHAR(20) NOT NULL DEFAULT 'pending',
            approved_by UUID, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
    """))

    # ── Notifications ─────────────────────────────────────────────────
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS notifications (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            recipient_id UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
            event VARCHAR(80) NOT NULL, payload JSONB NOT NULL DEFAULT '{}',
            channel VARCHAR(20) NOT NULL DEFAULT 'in_app',
            is_read BOOLEAN NOT NULL DEFAULT false, read_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS ix_notifications_recipient ON notifications(recipient_id, is_read);
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id UUID NOT NULL, employee_id UUID NOT NULL,
            fcm_token TEXT NOT NULL, platform VARCHAR(20) NOT NULL DEFAULT 'android',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE TABLE IF NOT EXISTS unpaid_leave_marks (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id UUID NOT NULL, employee_id UUID NOT NULL,
            start_date DATE NOT NULL, end_date DATE NOT NULL,
            total_days NUMERIC(6,2) NOT NULL
        );
    """))

    # ── Analytics materialized views ──────────────────────────────────
    op.execute(sa.text("""
        CREATE MATERIALIZED VIEW IF NOT EXISTS mv_attendance_daily_summary AS
        SELECT a.company_id, a.branch_id, a.date,
               COUNT(*) FILTER (WHERE a.status='present') AS present_count,
               COUNT(*) FILTER (WHERE a.status='absent') AS absent_count,
               COUNT(*) FILTER (WHERE a.status='late') AS late_count,
               COUNT(*) FILTER (WHERE a.status='on_leave') AS on_leave_count
        FROM attendance_records a GROUP BY a.company_id, a.branch_id, a.date
        WITH NO DATA;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_attendance_daily ON mv_attendance_daily_summary(company_id, branch_id, date);

        CREATE MATERIALIZED VIEW IF NOT EXISTS mv_payroll_cost_monthly AS
        SELECT date_trunc('month', pr.period_start) AS month, pr.company_id, pr.branch_id,
               SUM(pri.gross_salary) AS total_gross,
               SUM(pri.overtime_amount) AS total_overtime,
               SUM(pri.bonus_amount + pri.festival_bonus_amount) AS total_bonus,
               SUM(pri.total_deductions) AS total_deductions,
               SUM(pri.net_pay) AS total_net_pay,
               COUNT(DISTINCT pri.employee_id) AS employee_count
        FROM payroll_runs pr JOIN payroll_run_items pri ON pri.payroll_run_id=pr.id
        WHERE pr.status IN ('finalized','paid')
        GROUP BY date_trunc('month', pr.period_start), pr.company_id, pr.branch_id
        WITH NO DATA;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_payroll_cost ON mv_payroll_cost_monthly(month, company_id, branch_id);

        CREATE MATERIALIZED VIEW IF NOT EXISTS mv_department_headcount AS
        SELECT company_id, branch_id, role AS department_id, COUNT(*) AS headcount
        FROM employees WHERE is_active = true GROUP BY company_id, branch_id, role
        WITH NO DATA;
    """))


def downgrade() -> None:
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_department_headcount CASCADE")
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_payroll_cost_monthly CASCADE")
    op.execute("DROP MATERIALIZED VIEW IF EXISTS mv_attendance_daily_summary CASCADE")
    for tbl in ["unpaid_leave_marks", "push_subscriptions", "notifications", "overtime_requests", "overtime_records", "overtime_rules", "attendance_records", "holidays", "payroll_run_items", "payroll_runs", "bonuses", "tax_slabs", "salary_structures"]:
        op.execute(sa.text(f"DROP TABLE IF EXISTS {tbl} CASCADE"))
    for enum_name in ["salary_type_enum", "payroll_run_status_enum"]:
        op.execute(sa.text(f"DROP TYPE IF EXISTS {enum_name} CASCADE"))
