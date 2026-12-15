from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from app.core.schemas import Money, UTCDateTime, Weight
from app.modules.shipments.models import (
    PaymentState,
    ShipmentEvent,
    ShipmentStatus,
    ShipmentType,
)
from app.modules.users.schemas import Address, FullName, Phone, Region

WeightKg = Annotated[
    Decimal, Field(gt=0, le=1000, max_digits=7, decimal_places=3, allow_inf_nan=False)
]


class EstimateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin_region: Region
    destination_region: Region
    weight_kg: WeightKg
    shipment_type: ShipmentType = ShipmentType.STANDARD


class CreateDTO(EstimateDTO):
    # Accept the frontend's field names while retaining canonical ORM/output names.
    weight_kg: WeightKg = Field(validation_alias=AliasChoices("weight_kg", "weight"))
    sender_name: FullName
    sender_phone: Phone
    pickup_address: Address = Field(
        validation_alias=AliasChoices("pickup_address", "origin_address")
    )
    receiver_name: FullName
    receiver_phone: Phone
    delivery_address: Address = Field(
        validation_alias=AliasChoices("delivery_address", "dest_address")
    )


class UpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin_region: Region | None = None
    destination_region: Region | None = None
    weight_kg: WeightKg | None = None
    shipment_type: ShipmentType | None = None
    sender_name: FullName | None = None
    sender_phone: Phone | None = None
    pickup_address: Address | None = None
    receiver_name: FullName | None = None
    receiver_phone: Phone | None = None
    delivery_address: Address | None = None

    @model_validator(mode="before")
    @classmethod
    def require_non_null_changes(cls, value: object) -> object:
        if isinstance(value, Mapping):
            if not value:
                raise ValueError("At least one shipment field must be supplied")
            if any(field_value is None for field_value in value.values()):
                raise ValueError("Shipment fields cannot be null")
        return value


class CostDTO(BaseModel):
    amount: Money
    currency: str


class StatusLogDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    log_id: int
    shipment_id: int
    old_status: ShipmentStatus | None
    new_status: ShipmentStatus
    changed_by: int
    changed_at: UTCDateTime
    event: ShipmentEvent


class ShipmentDTO(CreateDTO):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    shipment_id: int
    tracking_id: str
    customer_id: int
    weight_kg: Weight
    cost: Money
    currency: str
    current_status: ShipmentStatus
    payment_state: PaymentState
    created_at: UTCDateTime
    updated_at: UTCDateTime
    status_logs: list[StatusLogDTO]
