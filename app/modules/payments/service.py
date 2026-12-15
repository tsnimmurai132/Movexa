"""Deterministic mock payments with atomic payment and shipment updates."""

from datetime import UTC, datetime
from uuid import uuid4

from app.core.errors import ConflictError, NotFoundError
from app.modules.payments.exceptions import (
    DuplicatePaymentReferenceError,
    DuplicateSuccessfulPaymentError,
)
from app.modules.payments.models import PaymentStatus, PaymentTransaction
from app.modules.payments.repository import PaymentRepository
from app.modules.shipments.exceptions import ConcurrentShipmentUpdateError
from app.modules.shipments.models import PaymentState, Shipment
from app.modules.shipments.policy import ShipmentPolicy
from app.modules.shipments.repository import ShipmentRepository


class MockPaymentService:
    def __init__(self, shipments: ShipmentRepository, payments: PaymentRepository):
        if shipments.db is not payments.db:
            raise ValueError("Shipment and payment repositories must share a session")
        self.shipments = shipments
        self.payments = payments

    @staticmethod
    def simulate(success: bool) -> PaymentStatus:
        return PaymentStatus.SUCCESS if success else PaymentStatus.FAILED

    def ensure_not_paid(self, shipment: Shipment) -> None:
        if (
            shipment.is_paid()
            or self.payments.find_successful(shipment.shipment_id) is not None
        ):
            raise ConflictError("Shipment has already been paid")

    def pay(
        self, shipment_id: int, customer_id: int, success: bool = True
    ) -> PaymentTransaction:
        try:
            with self.shipments.transaction():
                shipment = self.shipments.find_owned(
                    shipment_id, customer_id, for_update=True
                )
                if shipment is None:
                    raise NotFoundError("Shipment not found")
                self.ensure_not_paid(shipment)
                if not ShipmentPolicy.can_pay(shipment):
                    raise ConflictError("Shipment is no longer eligible for payment")
                payment = PaymentTransaction(
                    shipment_id=shipment.shipment_id,
                    amount=shipment.cost,
                    currency=shipment.currency,
                    status=self.simulate(success),
                    reference=f"MOCK-{uuid4().hex}",
                )
                # Even a failed attempt participates in optimistic concurrency,
                # so it cannot commit against a simultaneous cancellation/edit.
                shipment.updated_at = datetime.now(UTC)
                if payment.status == PaymentStatus.SUCCESS:
                    shipment.payment_state = PaymentState.PAID
                self.shipments.update(shipment)
                self.payments.save(payment)
            return payment
        except (
            ConcurrentShipmentUpdateError,
            DuplicateSuccessfulPaymentError,
            DuplicatePaymentReferenceError,
        ) as exc:
            raise ConflictError(str(exc)) from exc
