"""Explicit public projections; private log text never crosses this boundary."""

from app.core.errors import NotFoundError
from app.modules.shipments.models import Shipment, ShipmentStatus, StatusLog
from app.modules.shipments.repository import ShipmentRepository, StatusLogRepository
from app.modules.tracking.schemas import PublicTrackingDTO, StatusHistoryItemDTO


class TrackingService:
    def __init__(self, shipments: ShipmentRepository, logs: StatusLogRepository):
        if shipments.db is not logs.db:
            raise ValueError("Shipment and log repositories must share a session")
        self.shipments = shipments
        self.logs = logs

    def get_public_tracking(self, tracking_id: str) -> PublicTrackingDTO:
        shipment = self.shipments.find_by_tracking_id(tracking_id)
        if shipment is None:
            raise NotFoundError("Shipment not found")
        return self.map_to_public_dto(
            shipment, self.logs.list_by_shipment(shipment.shipment_id)
        )

    @staticmethod
    def public_note(log: StatusLog) -> str | None:
        # Allow only fixed application text, never user notes or interpolated data.
        if log.old_status == log.new_status:
            return None
        return {
            ShipmentStatus.CREATED: "Shipment created",
            ShipmentStatus.PICKED_UP: "Shipment picked up",
            ShipmentStatus.RECEIVED_AT_BRANCH: "Shipment received at a branch",
            ShipmentStatus.IN_TRANSIT: "Shipment in transit",
            ShipmentStatus.OUT_FOR_DELIVERY: "Shipment out for delivery",
            ShipmentStatus.DELIVERED: "Shipment delivered",
            ShipmentStatus.CANCELLED: "Shipment cancelled",
            ShipmentStatus.RETURNED: "Shipment returned",
        }.get(log.new_status)

    @classmethod
    def map_to_public_dto(
        cls, shipment: Shipment, logs: list[StatusLog]
    ) -> PublicTrackingDTO:
        return PublicTrackingDTO(
            tracking_id=shipment.tracking_id,
            current_status=shipment.current_status,
            history=[
                StatusHistoryItemDTO(
                    old_status=log.old_status,
                    new_status=log.new_status,
                    timestamp=log.changed_at,
                    note=cls.public_note(log),
                )
                for log in logs
            ],
        )
