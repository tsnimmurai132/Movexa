"""Add the Sprint 1 user hierarchy fields and staff/branch invariant.

Revision ID: 1b7d26c98a40
Revises: faa01d36d76b
"""

import sqlalchemy as sa

from alembic import op

revision = "1b7d26c98a40"
down_revision = "faa01d36d76b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(
            sa.Column("status", sa.String(20), server_default="ACTIVE", nullable=False)
        )
        batch.add_column(sa.Column("access_level", sa.String(100), nullable=True))
        batch.add_column(sa.Column("department", sa.String(100), nullable=True))
        batch.add_column(sa.Column("license_number", sa.String(50), nullable=True))
        batch.add_column(sa.Column("address", sa.String(255), nullable=True))
        batch.create_check_constraint(
            "ck_users_staff_branch",
            "(role IN ('BRANCH_MANAGER', 'DRIVER') AND branch_id IS NOT NULL) OR "
            "(role NOT IN ('BRANCH_MANAGER', 'DRIVER') AND branch_id IS NULL)",
        )


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_staff_branch", type_="check")
        for column in (
            "address",
            "license_number",
            "department",
            "access_level",
            "status",
        ):
            batch.drop_column(column)
