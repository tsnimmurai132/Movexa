"""Customer-only shipment HTTP contracts."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.modules.shipments.deps import CurrentCustomer, get_shipment_service
from app.modules.shipments.models import Shipment
from app.modules.shipments.schemas import (
    CostDTO,
    CreateDTO,
    EstimateDTO,
    ShipmentDTO,
    UpdateDTO,
)
from app.modules.shipments.service import ShipmentService

router = APIRouter(prefix="/api/shipments", tags=["shipments"])
ShipmentServiceDep = Annotated[ShipmentService, Depends(get_shipment_service)]
ShipmentId = Annotated[int, Path(gt=0)]


@router.post("/estimate", response_model=CostDTO)
def estimate_cost(
    data: EstimateDTO, customer: CurrentCustomer, service: ShipmentServiceDep
) -> CostDTO:
    return service.estimate_cost(data)


@router.post("", response_model=ShipmentDTO, status_code=status.HTTP_201_CREATED)
def create_shipment(
    data: CreateDTO, customer: CurrentCustomer, service: ShipmentServiceDep
) -> Shipment:
    return service.create_shipment(data, customer.user_id)


@router.get("/my-shipments", response_model=list[ShipmentDTO])
@router.get("", response_model=list[ShipmentDTO])
def list_my_shipments(
    customer: CurrentCustomer,
    service: ShipmentServiceDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> list[Shipment]:
    return service.list_my_shipments(customer.user_id, offset=offset, limit=limit)


@router.get("/{shipment_id}", response_model=ShipmentDTO)
def get_my_shipment(
    shipment_id: ShipmentId, customer: CurrentCustomer, service: ShipmentServiceDep
) -> Shipment:
    return service.get_my_shipment(shipment_id, customer.user_id)


@router.patch("/{shipment_id}", response_model=ShipmentDTO)
def edit_order(
    shipment_id: ShipmentId,
    data: UpdateDTO,
    customer: CurrentCustomer,
    service: ShipmentServiceDep,
) -> Shipment:
    return service.edit_order(shipment_id, data, customer.user_id)


@router.post("/{shipment_id}/cancel", response_model=ShipmentDTO)
def cancel_order(
    shipment_id: ShipmentId, customer: CurrentCustomer, service: ShipmentServiceDep
) -> Shipment:
    return service.cancel_order(shipment_id, customer.user_id)
