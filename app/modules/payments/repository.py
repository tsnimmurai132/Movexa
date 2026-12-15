"""Payment attempt persistence; the shipment transaction owns commit/rollback."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.payments.exceptions import (
    DuplicatePaymentReferenceError,
    DuplicateSuccessfulPaymentError,
)
from app.modules.payments.models import PaymentStatus, PaymentTransaction


class PaymentRepository:
    def __init__(self, db: Session):
        self.db = db

    def find_successful(self, shipment_id: int) -> PaymentTransaction | None:
        return self.db.scalar(
            select(PaymentTransaction).where(
                PaymentTransaction.shipment_id == shipment_id,
                PaymentTransaction.status == PaymentStatus.SUCCESS,
            )
        )

    def save(self, payment: PaymentTransaction) -> PaymentTransaction:
        self.db.add(payment)
        try:
            self.db.flush()
        except IntegrityError as exc:
            diagnostics = getattr(exc.orig, "diag", None)
            constraint = getattr(diagnostics, "constraint_name", None)
            if (
                constraint == "uq_payment_success_per_shipment"
                or str(exc.orig)
                == "UNIQUE constraint failed: payment_transactions.shipment_id"
            ):
                raise DuplicateSuccessfulPaymentError(
                    "Shipment has already been paid"
                ) from exc
            if (
                constraint == "uq_payment_transactions_reference"
                or str(exc.orig)
                == "UNIQUE constraint failed: payment_transactions.reference"
            ):
                raise DuplicatePaymentReferenceError(
                    "Payment reference already exists"
                ) from exc
            raise
        return payment
