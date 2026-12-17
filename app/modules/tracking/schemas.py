from pydantic import BaseModel, ConfigDict

from app.core.schemas import UTCDateTime
from app.modules.shipments.models import ShipmentStatus


class StatusHistoryItemDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    old_status: ShipmentStatus | None = None
    new_status: ShipmentStatus
    timestamp: UTCDateTime
    note: str | None = None


class PublicTrackingDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tracking_id: str
    current_status: ShipmentStatus
    history: list[StatusHistoryItemDTO]
