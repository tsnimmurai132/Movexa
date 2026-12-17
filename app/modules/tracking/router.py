from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.shipments.repository import ShipmentRepository, StatusLogRepository
from app.modules.tracking.schemas import PublicTrackingDTO
from app.modules.tracking.service import TrackingService

router = APIRouter(prefix="/tracking", tags=["tracking"])


def get_tracking_service(db: Annotated[Session, Depends(get_db)]) -> TrackingService:
    return TrackingService(ShipmentRepository(db), StatusLogRepository(db))


@router.get("/{tracking_id}", response_model=PublicTrackingDTO)
def get_public_tracking(
    tracking_id: Annotated[str, Path(min_length=1, max_length=40)],
    service: Annotated[TrackingService, Depends(get_tracking_service)],
) -> PublicTrackingDTO:
    return service.get_public_tracking(tracking_id)
