"""Reuse Sprint 1 identity/role dependencies and wire shipment services."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.branches.repository import BranchRepository
from app.modules.shipments.pricing import PricingService
from app.modules.shipments.repository import ShipmentRepository, StatusLogRepository
from app.modules.shipments.service import ShipmentService
from app.modules.shipments.tracking import TrackingIdGenerator
from app.modules.users.deps import require_roles
from app.modules.users.models import Role, User

CurrentCustomer = Annotated[User, Depends(require_roles(Role.CUSTOMER))]


def get_pricing_service() -> PricingService:
    return PricingService()


def get_shipment_service(
    db: Annotated[Session, Depends(get_db)],
    pricing: Annotated[PricingService, Depends(get_pricing_service)],
) -> ShipmentService:
    return ShipmentService(
        ShipmentRepository(db),
        StatusLogRepository(db),
        pricing,
        TrackingIdGenerator(),
        BranchRepository(db),
    )
