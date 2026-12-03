"""Add payroll configuration, run snapshots and unpaid leave bridge.

Revision ID: 0009_payroll
Revises: 0008_attendance
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0009_payroll"
down_revision = "0008_attendance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "salary_structures",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("salary_type", sa.String(20), nullable=False, server_default="monthly"),
        sa.Column("basic_salary", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("hourly_rate", sa.Numeric(12, 2), nullable=True),
        sa.Column("contract_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("allowances", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("pf_applicable", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("pf_employee_pct", sa.Numeric(5, 2), nullable=False, server_default="0"),
        sa.Column("pf_employer_pct", sa.Numeric(5, 2), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_salary_structures_company_id", "salary_structures", ["company_id"])
    op.create_table(
        "payroll_tax_slabs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("min_income", sa.Numeric(14, 2), nullable=False),
        sa.Column("max_income", sa.Numeric(14, 2), nullable=True),
        sa.Column("rate_pct", sa.Numeric(5, 2), nullable=False),
    )
    op.create_index("ix_payroll_tax_slabs_company_id", "payroll_tax_slabs", ["company_id"])
    op.create_table(
        "payroll_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("company_id", "period_start", "period_end", name="uq_payroll_run_company_period"),
    )
    op.create_index("ix_payroll_runs_company_id", "payroll_runs", ["company_id"])
    op.create_table(
        "payroll_run_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("payroll_run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("payroll_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("gross_salary", sa.Numeric(14, 2), nullable=False),
        sa.Column("total_deductions", sa.Numeric(14, 2), nullable=False),
        sa.Column("net_pay", sa.Numeric(14, 2), nullable=False),
        sa.Column("components", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("payroll_run_id", "employee_id", name="uq_payroll_run_employee"),
    )
    op.create_index("ix_payroll_run_items_company_id", "payroll_run_items", ["company_id"])
    op.create_index("ix_payroll_run_items_payroll_run_id", "payroll_run_items", ["payroll_run_id"])
    op.create_index("ix_payroll_run_items_employee_id", "payroll_run_items", ["employee_id"])
    op.create_table(
        "unpaid_leave_adjustments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("total_days", sa.Numeric(6, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("company_id", "employee_id", "start_date", "end_date", name="uq_unpaid_leave_adjustment_period"),
    )
    op.create_index("ix_unpaid_leave_adjustments_company_id", "unpaid_leave_adjustments", ["company_id"])
    op.create_index("ix_unpaid_leave_adjustments_employee_id", "unpaid_leave_adjustments", ["employee_id"])

    # Backfill approved unpaid leave already present before this bridge existed.
    op.execute("""
        INSERT INTO unpaid_leave_adjustments (id, company_id, employee_id, start_date, end_date, total_days)
        SELECT gen_random_uuid(), a.company_id, a.employee_id, a.start_date, a.end_date, a.total_days
        FROM leave_applications a
        JOIN leave_types t ON t.id = a.leave_type_id
        WHERE a.status = 'approved' AND t.is_paid = false
        ON CONFLICT (company_id, employee_id, start_date, end_date) DO NOTHING
    """)


def downgrade() -> None:
    op.drop_table("unpaid_leave_adjustments")
    op.drop_table("payroll_run_items")
    op.drop_table("payroll_runs")
    op.drop_table("payroll_tax_slabs")
    op.drop_table("salary_structures")
