from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.modules.branches.deps import CurrentAdmin, CurrentManager, get_branch_service
from app.modules.branches.models import Branch
from app.modules.branches.schemas import (
    AssignDriverDTO,
    AssignShipmentDTO,
    BranchCreateDTO,
    BranchDTO,
    BranchParcelDTO,
    BranchUpdateDTO,
    StatusUpdateDTO,
    TransferDTO,
)
from app.modules.branches.service import BranchService
from app.modules.shipments.models import Shipment

router = APIRouter(prefix="/branches", tags=["branches"])
Service = Annotated[BranchService, Depends(get_branch_service)]
Identifier = Annotated[int, Path(gt=0)]


@router.post("", response_model=BranchDTO, status_code=status.HTTP_201_CREATED)
def register_branch(
    data: BranchCreateDTO, actor: CurrentAdmin, service: Service
) -> Branch:
    return service.register_branch(data, actor.user_id)


@router.put("/{branch_id}", response_model=BranchDTO)
def update_branch(
    branch_id: Identifier, data: BranchUpdateDTO, actor: CurrentAdmin, service: Service
) -> Branch:
    return service.update_branch(branch_id, data, actor.user_id)


@router.get("/{branch_id}/parcels", response_model=list[BranchParcelDTO])
def list_parcels(
    branch_id: Identifier,
    actor: CurrentManager,
    service: Service,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> list[Shipment]:
    return service.list_parcels(branch_id, actor.user_id, offset=offset, limit=limit)


@router.post("/transfer", response_model=BranchParcelDTO)
def transfer_shipment(
    data: TransferDTO, actor: CurrentManager, service: Service
) -> Shipment:
    return service.transfer_shipment(data.shipment_id, data.to_branch_id, actor)


@router.post("/assign-shipment", response_model=BranchParcelDTO)
def assign_shipment(
    data: AssignShipmentDTO, actor: CurrentManager, service: Service
) -> Shipment:
    """Receive an unassigned shipment into the authenticated manager's branch."""
    return service.assign_shipment(data.shipment_id, actor)


@router.post("/assign-driver", response_model=BranchParcelDTO)
def assign_driver(
    data: AssignDriverDTO, actor: CurrentManager, service: Service
) -> Shipment:
    return service.assign_driver(data.shipment_id, data.driver_id, actor)


@router.patch("/shipments/{shipment_id}/status", response_model=BranchParcelDTO)
def update_status(
    shipment_id: Identifier,
    data: StatusUpdateDTO,
    actor: CurrentManager,
    service: Service,
) -> Shipment:
    return service.update_status(shipment_id, data.new_status, data.note, actor)
