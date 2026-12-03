"""Create shift scheduling and daily attendance records.

Revision ID: 0008_attendance
Revises: 0007_employee_auth
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0008_attendance"
down_revision = "0007_employee_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attendance_shifts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("grace_minutes", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("overtime_after_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("company_id", "name", name="uq_attendance_shift_company_name"),
    )
    op.create_index("ix_attendance_shifts_company_id", "attendance_shifts", ["company_id"])
    op.add_column("employees", sa.Column("shift_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_employees_shift_id", "employees", "attendance_shifts", ["shift_id"], ["id"], ondelete="SET NULL")
    op.create_table(
        "attendance_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("shift_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("attendance_shifts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("attendance_date", sa.Date(), nullable=False),
        sa.Column("check_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("check_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="present"),
        sa.Column("source", sa.String(20), nullable=False, server_default="manual"),
        sa.Column("leave_type_code", sa.String(20), nullable=True),
        sa.Column("duration_type", sa.String(20), nullable=True),
        sa.Column("late_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("overtime_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("company_id", "employee_id", "attendance_date", name="uq_attendance_company_employee_date"),
    )
    op.create_index("ix_attendance_records_company_id", "attendance_records", ["company_id"])
    op.create_index("ix_attendance_records_employee_id", "attendance_records", ["employee_id"])


def downgrade() -> None:
    op.drop_table("attendance_records")
    op.drop_constraint("fk_employees_shift_id", "employees", type_="foreignkey")
    op.drop_column("employees", "shift_id")
    op.drop_table("attendance_shifts")
