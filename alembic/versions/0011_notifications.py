"""Add in-app notifications and enforce one default approval step per level.

Revision ID: 0011_notifications
Revises: 0010_payroll_adjustments
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0011_notifications"
down_revision = "0010_payroll_adjustments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DELETE FROM leave_policy_approvers a
        USING leave_policy_approvers b
        WHERE a.company_id = b.company_id
          AND a.level = b.level
          AND a.leave_type_id IS NULL
          AND b.leave_type_id IS NULL
          AND a.id > b.id
    """)
    op.create_index(
        "uq_leave_policy_default_company_level",
        "leave_policy_approvers",
        ["company_id", "level"],
        unique=True,
        postgresql_where=sa.text("leave_type_id IS NULL"),
    )
    op.create_table(
        "notifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.String(80), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_notifications_company_id", "notifications", ["company_id"])
    op.create_index("ix_notifications_employee_id", "notifications", ["employee_id"])
    op.create_index("ix_notifications_user_created", "notifications", ["company_id", "employee_id", "created_at"])


def downgrade() -> None:
    op.drop_table("notifications")
    op.drop_index("uq_leave_policy_default_company_level", table_name="leave_policy_approvers")
