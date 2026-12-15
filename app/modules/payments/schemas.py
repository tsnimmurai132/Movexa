from pydantic import BaseModel, ConfigDict, StrictBool

from app.core.schemas import Money, UTCDateTime
from app.modules.payments.models import PaymentStatus


class MockPaymentDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    success: StrictBool = True


class PaymentDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    payment_id: int
    shipment_id: int
    amount: Money
    currency: str
    status: PaymentStatus
    reference: str
    created_at: UTCDateTime
