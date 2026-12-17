from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.schemas import UTCDateTime
from app.modules.shipments.models import ShipmentStatus
from app.modules.shipments.schemas import ShipmentDTO
from app.modules.users.schemas import Address, Region


class BranchCreateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Region
    location: Address
    region: Region


class BranchUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Region | None = None
    location: Address | None = None
    region: Region | None = None
    is_active: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def require_changes(cls, value: object) -> object:
        if isinstance(value, Mapping):
            if not value:
                raise ValueError("At least one branch field must be supplied")
            if any(item is None for item in value.values()):
                raise ValueError("Branch fields cannot be null")
        return value


class BranchDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    branch_id: int
    name: str
    location: str
    region: str
    is_active: bool
    created_at: UTCDateTime


class BranchParcelDTO(ShipmentDTO):
    current_branch_id: int | None
    assigned_driver_id: int | None
    version_id: int


class TransferDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shipment_id: int = Field(gt=0)
    to_branch_id: int = Field(gt=0)


class AssignDriverDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shipment_id: int = Field(gt=0)
    driver_id: int = Field(gt=0)


class AssignShipmentDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shipment_id: int = Field(gt=0)


class StatusUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_status: ShipmentStatus
    note: str | None = Field(default=None, max_length=1000)
