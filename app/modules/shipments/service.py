"""Customer shipment use cases; HTTP and persistence details stay at the edges."""

from datetime import UTC, datetime

from app.core.errors import ConflictError, NotFoundError
from app.modules.branches.repository import BranchRepository
from app.modules.shipments.exceptions import (
    ConcurrentShipmentUpdateError,
    DuplicateTrackingIdError,
)
from app.modules.shipments.models import (
    PaymentState,
    Shipment,
    ShipmentEvent,
    ShipmentStatus,
    StatusLog,
)
from app.modules.shipments.policy import ShipmentPolicy
from app.modules.shipments.pricing import PricingService
from app.modules.shipments.repository import ShipmentRepository, StatusLogRepository
from app.modules.shipments.schemas import CostDTO, CreateDTO, EstimateDTO, UpdateDTO
from app.modules.shipments.tracking import TrackingIdGenerator

MAX_TRACKING_ATTEMPTS = 5
_PRICING_FIELDS = {"origin_region", "destination_region", "weight_kg", "shipment_type"}


class ShipmentService:
    def __init__(
        self,
        shipments: ShipmentRepository,
        logs: StatusLogRepository,
        pricing: PricingService,
        tracking: TrackingIdGenerator,
        branches: BranchRepository | None = None,
    ):
        branches = branches if branches is not None else BranchRepository(shipments.db)
        if shipments.db is not logs.db or shipments.db is not branches.db:
            raise ValueError("Shipment, log, and branch repositories must share a session")
        self.shipments = shipments
        self.logs = logs
        self.pricing = pricing
        self.tracking = tracking
        self.branches = branches

    def estimate_cost(self, data: EstimateDTO) -> CostDTO:
        return self.pricing.calculate(data)

    def create_shipment(self, data: CreateDTO, customer_id: int) -> Shipment:
        quote = self.estimate_cost(data)
        for _ in range(MAX_TRACKING_ATTEMPTS):
            shipment = Shipment(
                **data.model_dump(),
                customer_id=customer_id,
                tracking_id=self.tracking.generate(),
                cost=quote.amount,
                currency=quote.currency,
                current_status=ShipmentStatus.CREATED,
                payment_state=PaymentState.UNPAID,
            )
            try:
                with self.shipments.transaction():
                    # Repeat the lookup after a tracking collision rolls back the
                    # transaction. Unmatched origins remain available for intake.
                    branch = self.branches.find_for_origin_region(data.origin_region)
                    shipment.current_branch_id = (
                        branch.branch_id if branch is not None else None
                    )
                    self.shipments.save(shipment)
                    self.logs.append(
                        StatusLog(
                            shipment=shipment,
                            old_status=None,
                            new_status=ShipmentStatus.CREATED,
                            changed_by=customer_id,
                            event=ShipmentEvent.CREATED,
                        )
                    )
                return shipment
            except DuplicateTrackingIdError:
                continue
        raise ConflictError("Unable to allocate a tracking ID; retry the operation")

    def list_my_shipments(
        self, customer_id: int, *, offset: int = 0, limit: int = 100
    ) -> list[Shipment]:
        return self.shipments.list_owned(customer_id, offset=offset, limit=limit)

    def get_my_shipment(self, shipment_id: int, customer_id: int) -> Shipment:
        return self._owned(shipment_id, customer_id)

    def _owned(
        self, shipment_id: int, customer_id: int, *, for_update: bool = False
    ) -> Shipment:
        shipment = self.shipments.find_owned(
            shipment_id, customer_id, for_update=for_update
        )
        if shipment is None:
            # Conceal whether another customer's shipment exists.
            raise NotFoundError("Shipment not found")
        return shipment

    def edit_order(
        self, shipment_id: int, data: UpdateDTO, customer_id: int
    ) -> Shipment:
        try:
            with self.shipments.transaction():
                shipment = self._owned(shipment_id, customer_id, for_update=True)
                if not ShipmentPolicy.can_edit(shipment):
                    raise ConflictError("Shipment is no longer eligible for editing")
                changes = data.model_dump(exclude_unset=True)
                for field, value in changes.items():
                    setattr(shipment, field, value)
                if changes.keys() & _PRICING_FIELDS:
                    quote = self.estimate_cost(
                        EstimateDTO(
                            origin_region=shipment.origin_region,
                            destination_region=shipment.destination_region,
                            weight_kg=shipment.weight_kg,
                            shipment_type=shipment.shipment_type,
                        )
                    )
                    shipment.cost = quote.amount
                    shipment.currency = quote.currency
                shipment.updated_at = datetime.now(UTC)
                self.shipments.update(shipment)
                self.logs.append(
                    StatusLog(
                        shipment=shipment,
                        old_status=shipment.current_status,
                        new_status=shipment.current_status,
                        changed_by=customer_id,
                        event=ShipmentEvent.EDITED,
                    )
                )
            return shipment
        except ConcurrentShipmentUpdateError as exc:
            raise ConflictError(str(exc)) from exc

    def cancel_order(self, shipment_id: int, customer_id: int) -> Shipment:
        try:
            with self.shipments.transaction():
                shipment = self._owned(shipment_id, customer_id, for_update=True)
                if not ShipmentPolicy.can_cancel(shipment):
                    raise ConflictError(
                        "Shipment is no longer eligible for cancellation"
                    )
                old_status = shipment.current_status
                shipment.current_status = ShipmentStatus.CANCELLED
                shipment.updated_at = datetime.now(UTC)
                self.shipments.update(shipment)
                self.logs.append(
                    StatusLog(
                        shipment=shipment,
                        old_status=old_status,
                        new_status=ShipmentStatus.CANCELLED,
                        changed_by=customer_id,
                        event=ShipmentEvent.CANCELLED,
                    )
                )
            return shipment
        except ConcurrentShipmentUpdateError as exc:
            raise ConflictError(str(exc)) from exc
