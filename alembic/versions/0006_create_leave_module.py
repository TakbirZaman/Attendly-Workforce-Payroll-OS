"""create leave management module tables

Revision ID: 0006_create_leave_module
Revises: 0005_employee_management
Create Date: 2026-09-08

Merge/hardening pass: added leave_types.max_consecutive_days (nullable
integer, checked > 0 when set) to back LeaveType.max_consecutive_days /
the new ExceedsMaxConsecutiveDays validation in leave_service.py. If this
migration has already been applied in an environment, ship the added
column as a follow-up migration (0007_leave_max_consecutive_days.py)
instead of editing this file in place.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_create_leave_module"
down_revision = "0005_employee_management"
branch_labels = None
depends_on = None


def upgrade() -> None:
    accrual_frequency_enum_create = postgresql.ENUM(
        "monthly", "yearly", "none", name="accrual_frequency_enum"
    )
    leave_app_status_enum_create = postgresql.ENUM(
        "pending", "approved", "rejected", "cancelled", "escalated",
        name="leave_application_status_enum",
    )
    leave_duration_enum_create = postgresql.ENUM(
        "full_day", "first_half", "second_half", name="leave_duration_type_enum"
    )
    approval_step_status_enum_create = postgresql.ENUM(
        "pending", "approved", "rejected", "cancelled", "escalated",
        name="leave_approval_step_status_enum",
    )

    bind = op.get_bind()
    accrual_frequency_enum_create.create(bind, checkfirst=True)
    leave_app_status_enum_create.create(bind, checkfirst=True)
    leave_duration_enum_create.create(bind, checkfirst=True)
    approval_step_status_enum_create.create(bind, checkfirst=True)

    # Use create_type=False for table columns to avoid duplicate creation
    accrual_frequency_enum = postgresql.ENUM(
        "monthly", "yearly", "none", name="accrual_frequency_enum", create_type=False
    )
    leave_app_status_enum = postgresql.ENUM(
        "pending", "approved", "rejected", "cancelled", "escalated",
        name="leave_application_status_enum", create_type=False
    )
    leave_duration_enum = postgresql.ENUM(
        "full_day", "first_half", "second_half", name="leave_duration_type_enum", create_type=False
    )
    approval_step_status_enum = postgresql.ENUM(
        "pending", "approved", "rejected", "cancelled", "escalated",
        name="leave_approval_step_status_enum", create_type=False
    )

    op.create_table(
        "leave_types",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("max_days_per_year", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_consecutive_days", sa.Integer(), nullable=True),
        sa.Column("accrual_frequency", accrual_frequency_enum, nullable=False, server_default="monthly"),
        sa.Column("accrual_rate", sa.Numeric(6, 3), nullable=False, server_default="0"),
        sa.Column("carry_forward_allowed", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("max_carry_forward_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("encashable", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("requires_document_proof", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("min_days_notice", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_paid", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("gender_restriction", sa.String(10), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("company_id", "code", name="uq_leave_type_company_code"),
        sa.CheckConstraint("max_days_per_year >= 0", name="ck_leave_type_max_days_nonneg"),
        sa.CheckConstraint(
            "max_consecutive_days IS NULL OR max_consecutive_days > 0",
            name="ck_leave_type_max_consecutive_positive",
        ),
    )

    op.create_table(
        "leave_balances",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("leave_type_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("leave_types.id", ondelete="CASCADE"), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("opening_balance", sa.Numeric(6, 2), nullable=False, server_default="0"),
        sa.Column("accrued_days", sa.Numeric(6, 2), nullable=False, server_default="0"),
        sa.Column("used_days", sa.Numeric(6, 2), nullable=False, server_default="0"),
        sa.Column("carried_forward_days", sa.Numeric(6, 2), nullable=False, server_default="0"),
        sa.Column("encashed_days", sa.Numeric(6, 2), nullable=False, server_default="0"),
        sa.Column("available_days", sa.Numeric(6, 2), nullable=False, server_default="0"),
        sa.Column("last_accrual_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("employee_id", "leave_type_id", "year", name="uq_leave_balance_emp_type_year"),
        sa.CheckConstraint("available_days >= 0", name="ck_leave_balance_nonneg"),
    )

    op.create_table(
        "leave_applications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("leave_type_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("leave_types.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("duration_type", leave_duration_enum, nullable=False, server_default="full_day"),
        sa.Column("total_days", sa.Numeric(6, 2), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("document_url", sa.String(500), nullable=True),
        sa.Column("status", leave_app_status_enum, nullable=False, server_default="pending"),
        sa.Column("current_approval_level", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("applied_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("end_date >= start_date", name="ck_leave_app_date_order"),
    )
    op.create_index("ix_leave_applications_status", "leave_applications", ["status"])

    op.create_table(
        "leave_approval_steps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("leave_application_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("leave_applications.id", ondelete="CASCADE"), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("approver_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id"), nullable=False),
        sa.Column("status", approval_step_status_enum, nullable=False, server_default="pending"),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("acted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("leave_application_id", "level", name="uq_leave_approval_app_level"),
    )

    op.create_table(
        "leave_policy_approvers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("leave_type_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("leave_types.id", ondelete="CASCADE"), nullable=True),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("approver_role", sa.String(50), nullable=False),
        sa.Column("auto_escalate_after_hours", sa.Integer(), nullable=True),
        sa.UniqueConstraint("company_id", "leave_type_id", "level", name="uq_leave_policy_company_type_level"),
    )


def downgrade() -> None:
    op.drop_table("leave_policy_approvers")
    op.drop_table("leave_approval_steps")
    op.drop_table("leave_applications")
    op.drop_table("leave_balances")
    op.drop_table("leave_types")
    for enum_name in (
        "leave_approval_step_status_enum",
        "leave_duration_type_enum",
        "leave_application_status_enum",
        "accrual_frequency_enum",
    ):
        op.execute(f"DROP TYPE IF EXISTS {enum_name}")
