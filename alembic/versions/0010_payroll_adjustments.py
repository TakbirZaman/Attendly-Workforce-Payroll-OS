"""Add payroll-period bonuses and deductions.

Revision ID: 0010_payroll_adjustments
Revises: 0009_payroll
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0010_payroll_adjustments"
down_revision = "0009_payroll"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payroll_adjustments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("ad_hoc_bonus", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("festival_bonus", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("loan_deduction", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("other_deductions", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("notes", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("company_id", "employee_id", "period_start", "period_end", name="uq_payroll_adjustment_employee_period"),
    )
    op.create_index("ix_payroll_adjustments_company_id", "payroll_adjustments", ["company_id"])
    op.create_index("ix_payroll_adjustments_employee_id", "payroll_adjustments", ["employee_id"])


def downgrade() -> None:
    op.drop_table("payroll_adjustments")
