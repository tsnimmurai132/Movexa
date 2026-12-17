"""Extend branches and shipment operations without replacing Sprint 2 data.

Revision ID: c7a32e19d804
Revises: 94e2c17ab603
"""

import sqlalchemy as sa

from alembic import op

revision = "c7a32e19d804"
down_revision = "94e2c17ab603"
branch_labels = None
depends_on = None

OLD_STATUSES = ("CREATED", "PICKED_UP", "IN_TRANSIT", "DELIVERED", "CANCELLED")
NEW_STATUSES = (*OLD_STATUSES, "RECEIVED_AT_BRANCH", "OUT_FOR_DELIVERY", "RETURNED")
OLD_EVENTS = ("CREATED", "EDITED", "CANCELLED")
NEW_EVENTS = (*OLD_EVENTS, "STATUS_CHANGED", "TRANSFERRED", "DRIVER_ASSIGNED")


def _enum(values: tuple[str, ...], name: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True)


def _change_enum(batch, column, name, old, new, *, nullable=False):
    # Supplying the named existing schema type replaces its CHECK constraint too.
    batch.alter_column(
        column,
        existing_type=_enum(old, name),
        type_=_enum(new, name),
        existing_nullable=nullable,
    )


def upgrade() -> None:
    with op.batch_alter_table("branches") as batch:
        batch.add_column(
            sa.Column("region", sa.String(100), nullable=False, server_default="")
        )
        batch.add_column(
            sa.Column(
                "is_active", sa.Boolean(), nullable=False, server_default=sa.true()
            )
        )

    with op.batch_alter_table("shipments") as batch:
        batch.add_column(sa.Column("current_branch_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("assigned_driver_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_shipments_current_branch",
            "branches",
            ["current_branch_id"],
            ["branch_id"],
        )
        batch.create_foreign_key(
            "fk_shipments_assigned_driver", "users", ["assigned_driver_id"], ["user_id"]
        )
        batch.create_index("ix_shipments_current_branch_id", ["current_branch_id"])
        batch.create_index("ix_shipments_assigned_driver_id", ["assigned_driver_id"])
        _change_enum(
            batch, "current_status", "shipment_status", OLD_STATUSES, NEW_STATUSES
        )

    with op.batch_alter_table("status_logs") as batch:
        batch.add_column(sa.Column("note", sa.String(1000), nullable=True))
        _change_enum(
            batch,
            "old_status",
            "status_log_old_status",
            OLD_STATUSES,
            NEW_STATUSES,
            nullable=True,
        )
        _change_enum(
            batch, "new_status", "status_log_new_status", OLD_STATUSES, NEW_STATUSES
        )
        _change_enum(batch, "event", "shipment_event", OLD_EVENTS, NEW_EVENTS)


def downgrade() -> None:
    # Do this before any DDL: Sprint 2 cannot represent these operational events.
    bind = op.get_bind()
    shipments = sa.table("shipments", sa.column("current_status", sa.String()))
    logs = sa.table(
        "status_logs",
        sa.column("old_status", sa.String()),
        sa.column("new_status", sa.String()),
        sa.column("event", sa.String()),
    )
    incompatible_shipment = bind.scalar(
        sa.select(sa.func.count())
        .select_from(shipments)
        .where(shipments.c.current_status.not_in(OLD_STATUSES))
    )
    incompatible_history = bind.scalar(
        sa.select(sa.func.count())
        .select_from(logs)
        .where(
            sa.or_(
                logs.c.old_status.not_in(OLD_STATUSES),
                logs.c.new_status.not_in(OLD_STATUSES),
                logs.c.event.not_in(OLD_EVENTS),
            )
        )
    )
    if incompatible_shipment or incompatible_history:
        raise RuntimeError(
            "Cannot downgrade: Sprint 3 shipment statuses or history would be lost"
        )

    with op.batch_alter_table("status_logs") as batch:
        _change_enum(
            batch,
            "old_status",
            "status_log_old_status",
            NEW_STATUSES,
            OLD_STATUSES,
            nullable=True,
        )
        _change_enum(
            batch, "new_status", "status_log_new_status", NEW_STATUSES, OLD_STATUSES
        )
        _change_enum(batch, "event", "shipment_event", NEW_EVENTS, OLD_EVENTS)
        batch.drop_column("note")

    with op.batch_alter_table("shipments") as batch:
        batch.drop_index("ix_shipments_current_branch_id")
        batch.drop_index("ix_shipments_assigned_driver_id")
        batch.drop_constraint("fk_shipments_current_branch", type_="foreignkey")
        batch.drop_constraint("fk_shipments_assigned_driver", type_="foreignkey")
        batch.drop_column("assigned_driver_id")
        batch.drop_column("current_branch_id")
        _change_enum(
            batch, "current_status", "shipment_status", NEW_STATUSES, OLD_STATUSES
        )

    with op.batch_alter_table("branches") as batch:
        batch.drop_column("is_active")
        batch.drop_column("region")
