"""Add customer shipments, status history, and mock payment transactions.

Revision ID: 94e2c17ab603
Revises: 1b7d26c98a40
"""

import sqlalchemy as sa

from alembic import op

revision = "94e2c17ab603"
down_revision = "1b7d26c98a40"
branch_labels = None
depends_on = None


def _shipment_status(name: str) -> sa.Enum:
    return sa.Enum(
        "CREATED",
        "PICKED_UP",
        "IN_TRANSIT",
        "DELIVERED",
        "CANCELLED",
        name=name,
        native_enum=False,
        create_constraint=True,
    )


def upgrade() -> None:
    op.create_table(
        "shipments",
        sa.Column("shipment_id", sa.Integer(), nullable=False),
        sa.Column("tracking_id", sa.String(40), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("sender_name", sa.String(100), nullable=False),
        sa.Column("sender_phone", sa.String(20), nullable=False),
        sa.Column("receiver_name", sa.String(100), nullable=False),
        sa.Column("receiver_phone", sa.String(20), nullable=False),
        sa.Column("pickup_address", sa.String(255), nullable=False),
        sa.Column("delivery_address", sa.String(255), nullable=False),
        sa.Column("origin_region", sa.String(100), nullable=False),
        sa.Column("destination_region", sa.String(100), nullable=False),
        sa.Column("weight_kg", sa.Numeric(9, 3), nullable=False),
        sa.Column(
            "shipment_type",
            sa.Enum(
                "STANDARD",
                "EXPRESS",
                name="shipment_type",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("cost", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column(
            "current_status",
            _shipment_status("shipment_status"),
            server_default="CREATED",
            nullable=False,
        ),
        sa.Column(
            "payment_state",
            sa.Enum(
                "UNPAID",
                "PAID",
                name="shipment_payment_state",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="UNPAID",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("version_id", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "weight_kg > 0 AND weight_kg <= 1000", name="ck_shipments_weight_kg"
        ),
        sa.CheckConstraint("cost > 0", name="ck_shipments_cost_positive"),
        sa.ForeignKeyConstraint(["customer_id"], ["users.user_id"]),
        sa.PrimaryKeyConstraint("shipment_id"),
        sa.UniqueConstraint("tracking_id", name="uq_shipments_tracking_id"),
    )
    op.create_index("ix_shipments_customer_id", "shipments", ["customer_id"])

    op.create_table(
        "status_logs",
        sa.Column("log_id", sa.Integer(), nullable=False),
        sa.Column("shipment_id", sa.Integer(), nullable=False),
        sa.Column(
            "old_status", _shipment_status("status_log_old_status"), nullable=True
        ),
        sa.Column(
            "new_status", _shipment_status("status_log_new_status"), nullable=False
        ),
        sa.Column("changed_by", sa.Integer(), nullable=False),
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "event",
            sa.Enum(
                "CREATED",
                "EDITED",
                "CANCELLED",
                name="shipment_event",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.shipment_id"]),
        sa.ForeignKeyConstraint(["changed_by"], ["users.user_id"]),
        sa.PrimaryKeyConstraint("log_id"),
    )
    op.create_index("ix_status_logs_shipment_id", "status_logs", ["shipment_id"])
    op.create_index("ix_status_logs_changed_by", "status_logs", ["changed_by"])

    op.create_table(
        "payment_transactions",
        sa.Column("payment_id", sa.Integer(), nullable=False),
        sa.Column("shipment_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "SUCCESS",
                "FAILED",
                name="payment_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("reference", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "amount > 0", name="ck_payment_transactions_amount_positive"
        ),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.shipment_id"]),
        sa.PrimaryKeyConstraint("payment_id"),
        sa.UniqueConstraint("reference", name="uq_payment_transactions_reference"),
    )
    op.create_index(
        "ix_payment_transactions_shipment_id", "payment_transactions", ["shipment_id"]
    )
    op.create_index(
        "uq_payment_success_per_shipment",
        "payment_transactions",
        ["shipment_id"],
        unique=True,
        sqlite_where=sa.text("status = 'SUCCESS'"),
        postgresql_where=sa.text("status = 'SUCCESS'"),
    )


def downgrade() -> None:
    op.drop_index("uq_payment_success_per_shipment", table_name="payment_transactions")
    op.drop_index(
        "ix_payment_transactions_shipment_id", table_name="payment_transactions"
    )
    op.drop_table("payment_transactions")
    op.drop_index("ix_status_logs_changed_by", table_name="status_logs")
    op.drop_index("ix_status_logs_shipment_id", table_name="status_logs")
    op.drop_table("status_logs")
    op.drop_index("ix_shipments_customer_id", table_name="shipments")
    op.drop_table("shipments")
