"""Role-specific lifecycle rules shared by branch operations."""

from typing import ClassVar

from app.core.errors import ConflictError, ForbiddenError
from app.modules.shipments.models import ShipmentStatus
from app.modules.users.models import Role


class TransitionValidator:
    _transitions: ClassVar[dict[ShipmentStatus, tuple[ShipmentStatus, ...]]] = {
        ShipmentStatus.CREATED: (ShipmentStatus.PICKED_UP, ShipmentStatus.CANCELLED),
        ShipmentStatus.PICKED_UP: (
            ShipmentStatus.RECEIVED_AT_BRANCH,
            ShipmentStatus.IN_TRANSIT,
        ),
        ShipmentStatus.RECEIVED_AT_BRANCH: (
            ShipmentStatus.IN_TRANSIT,
            ShipmentStatus.OUT_FOR_DELIVERY,
        ),
        ShipmentStatus.IN_TRANSIT: (ShipmentStatus.RECEIVED_AT_BRANCH,),
        ShipmentStatus.OUT_FOR_DELIVERY: (
            ShipmentStatus.DELIVERED,
            ShipmentStatus.RETURNED,
        ),
        ShipmentStatus.DELIVERED: (),
        ShipmentStatus.CANCELLED: (),
        ShipmentStatus.RETURNED: (),
    }
    _operators = frozenset({Role.SUPER_ADMIN, Role.ADMIN, Role.BRANCH_MANAGER})

    @classmethod
    def allowed_transitions(
        cls, current_status: ShipmentStatus, role: Role
    ) -> list[ShipmentStatus]:
        options = cls._transitions.get(current_status, ())
        if role in cls._operators:
            return list(options)
        if role == Role.DRIVER and current_status == ShipmentStatus.OUT_FOR_DELIVERY:
            return list(options)
        if role == Role.CUSTOMER and current_status == ShipmentStatus.CREATED:
            return [ShipmentStatus.CANCELLED]
        return []

    @classmethod
    def validate(
        cls, current_status: ShipmentStatus, new_status: ShipmentStatus, role: Role
    ) -> None:
        if new_status not in cls._transitions.get(current_status, ()):
            raise ConflictError("Invalid shipment status transition")
        if new_status not in cls.allowed_transitions(current_status, role):
            raise ForbiddenError("Role cannot perform this shipment status transition")
