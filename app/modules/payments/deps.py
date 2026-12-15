from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.payments.repository import PaymentRepository
from app.modules.payments.service import MockPaymentService
from app.modules.shipments.repository import ShipmentRepository


def get_mock_payment_service(
    db: Annotated[Session, Depends(get_db)],
) -> MockPaymentService:
    return MockPaymentService(ShipmentRepository(db), PaymentRepository(db))
