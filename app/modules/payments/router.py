from typing import Annotated

from fastapi import APIRouter, Depends, Path, status

from app.modules.payments.deps import get_mock_payment_service
from app.modules.payments.models import PaymentTransaction
from app.modules.payments.schemas import MockPaymentDTO, PaymentDTO
from app.modules.payments.service import MockPaymentService
from app.modules.shipments.deps import CurrentCustomer

router = APIRouter(prefix="/api/shipments", tags=["mock-payments"])


@router.post(
    "/{shipment_id}/pay",
    response_model=PaymentDTO,
    status_code=status.HTTP_201_CREATED,
)
def pay(
    shipment_id: Annotated[int, Path(gt=0)],
    data: MockPaymentDTO,
    customer: CurrentCustomer,
    service: Annotated[MockPaymentService, Depends(get_mock_payment_service)],
) -> PaymentTransaction:
    return service.pay(shipment_id, customer.user_id, data.success)
