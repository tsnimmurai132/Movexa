from app.modules.shipments.models import PaymentState, Shipment, ShipmentStatus


class ShipmentPolicy:
    """Lifecycle rules; the service checks customer ownership separately."""

    @staticmethod
    def can_edit(shipment: Shipment) -> bool:
        # A successful payment freezes the price and the fields that determine it.
        return (
            shipment.current_status == ShipmentStatus.CREATED
            and shipment.payment_state == PaymentState.UNPAID
        )

    @staticmethod
    def can_cancel(shipment: Shipment) -> bool:
        # Cancelling a paid order preserves payment history; this sprint has no refunds.
        return shipment.current_status == ShipmentStatus.CREATED

    @staticmethod
    def can_pay(shipment: Shipment) -> bool:
        return (
            shipment.current_status == ShipmentStatus.CREATED
            and shipment.payment_state == PaymentState.UNPAID
        )
