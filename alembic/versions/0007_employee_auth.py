"""Add employee login credentials and role grants.

Revision ID: 0007_employee_auth
Revises: 0006_create_leave_module
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007_employee_auth"
down_revision = "0006_create_leave_module"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("employees", sa.Column("name", sa.String(100), nullable=False, server_default="Employee"))
    op.add_column("employees", sa.Column("email", sa.String(254), nullable=True))
    op.add_column("employees", sa.Column("password_hash", sa.String(256), nullable=True))
    op.add_column(
        "employees",
        sa.Column(
            "roles",
            postgresql.ARRAY(sa.String(50)),
            nullable=False,
            server_default=sa.text("ARRAY['employee']::varchar[]"),
        ),
    )
    op.create_index("ix_employees_email", "employees", ["email"], unique=True)
    op.alter_column("employees", "name", server_default=None)


def downgrade() -> None:
    op.drop_index("ix_employees_email", table_name="employees")
    op.drop_column("employees", "roles")
    op.drop_column("employees", "password_hash")
    op.drop_column("employees", "email")
    op.drop_column("employees", "name")
