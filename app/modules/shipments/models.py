from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum as PythonEnum
from typing import TYPE_CHECKING, ClassVar

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.modules.users.models import Customer, User

if TYPE_CHECKING:
    from app.modules.payments.models import PaymentTransaction


class ShipmentStatus(str, PythonEnum):
    CREATED = "CREATED"
    PICKED_UP = "PICKED_UP"
    IN_TRANSIT = "IN_TRANSIT"
    RECEIVED_AT_BRANCH = "RECEIVED_AT_BRANCH"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    RETURNED = "RETURNED"
    CANCELLED = "CANCELLED"


class ShipmentType(str, PythonEnum):
    STANDARD = "STANDARD"
    EXPRESS = "EXPRESS"


class PaymentState(str, PythonEnum):
    UNPAID = "UNPAID"
    PAID = "PAID"


class ShipmentEvent(str, PythonEnum):
    CREATED = "CREATED"
    EDITED = "EDITED"
    CANCELLED = "CANCELLED"
    STATUS_CHANGED = "STATUS_CHANGED"
    TRANSFERRED = "TRANSFERRED"
    DRIVER_ASSIGNED = "DRIVER_ASSIGNED"


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("tracking_id", name="uq_shipments_tracking_id"),
        CheckConstraint(
            "weight_kg > 0 AND weight_kg <= 1000", name="ck_shipments_weight_kg"
        ),
        CheckConstraint("cost > 0", name="ck_shipments_cost_positive"),
    )

    shipment_id: Mapped[int] = mapped_column(primary_key=True)
    tracking_id: Mapped[str] = mapped_column(String(40))
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    current_branch_id: Mapped[int | None] = mapped_column(
        ForeignKey("branches.branch_id"), nullable=True, index=True
    )
    assigned_driver_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.user_id"), nullable=True, index=True
    )
    sender_name: Mapped[str] = mapped_column(String(100))
    sender_phone: Mapped[str] = mapped_column(String(20))
    receiver_name: Mapped[str] = mapped_column(String(100))
    receiver_phone: Mapped[str] = mapped_column(String(20))
    pickup_address: Mapped[str] = mapped_column(String(255))
    delivery_address: Mapped[str] = mapped_column(String(255))
    origin_region: Mapped[str] = mapped_column(String(100))
    destination_region: Mapped[str] = mapped_column(String(100))
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(9, 3))
    shipment_type: Mapped[ShipmentType] = mapped_column(
        Enum(
            ShipmentType,
            name="shipment_type",
            native_enum=False,
            create_constraint=True,
        )
    )
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3))
    current_status: Mapped[ShipmentStatus] = mapped_column(
        Enum(
            ShipmentStatus,
            name="shipment_status",
            native_enum=False,
            create_constraint=True,
        ),
        default=ShipmentStatus.CREATED,
        server_default=ShipmentStatus.CREATED.value,
    )
    payment_state: Mapped[PaymentState] = mapped_column(
        Enum(
            PaymentState,
            name="shipment_payment_state",
            native_enum=False,
            create_constraint=True,
        ),
        default=PaymentState.UNPAID,
        server_default=PaymentState.UNPAID.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        server_default=func.now(),
        onupdate=_utc_now,
    )
    version_id: Mapped[int] = mapped_column(default=1, server_default="1")

    customer: Mapped[Customer] = relationship(foreign_keys=[customer_id])
    status_logs: Mapped[list["StatusLog"]] = relationship(
        back_populates="shipment",
        cascade="all, delete-orphan",
        order_by="[StatusLog.changed_at, StatusLog.log_id]",
    )
    payments: Mapped[list["PaymentTransaction"]] = relationship(
        back_populates="shipment",
        cascade="all, delete-orphan",
        order_by="[PaymentTransaction.created_at, PaymentTransaction.payment_id]",
    )

    __mapper_args__: ClassVar[dict[str, object]] = {"version_id_col": version_id}

    def is_paid(self) -> bool:
        return self.payment_state == PaymentState.PAID


class StatusLog(Base):
    __tablename__ = "status_logs"

    log_id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(
        ForeignKey("shipments.shipment_id"), index=True
    )
    old_status: Mapped[ShipmentStatus | None] = mapped_column(
        Enum(
            ShipmentStatus,
            name="status_log_old_status",
            native_enum=False,
            create_constraint=True,
        ),
        nullable=True,
    )
    new_status: Mapped[ShipmentStatus] = mapped_column(
        Enum(
            ShipmentStatus,
            name="status_log_new_status",
            native_enum=False,
            create_constraint=True,
        )
    )
    changed_by: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, server_default=func.now()
    )
    event: Mapped[ShipmentEvent] = mapped_column(
        Enum(
            ShipmentEvent,
            name="shipment_event",
            native_enum=False,
            create_constraint=True,
        )
    )

    shipment: Mapped[Shipment] = relationship(back_populates="status_logs")
    actor: Mapped[User] = relationship()
