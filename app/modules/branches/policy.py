"""Branch authorization and operational eligibility without persistence queries."""

from app.core.errors import ConflictError, ForbiddenError
from app.modules.branches.models import Branch
from app.modules.shipments.models import Shipment
from app.modules.users.models import Driver, Role, User


def _area(value: str | None) -> str:
    return (value or "").strip().casefold()


class BranchPolicy:
    @staticmethod
    def validate_manager_scope(actor: User, branch: Branch) -> None:
        if (
            actor.role != Role.BRANCH_MANAGER
            or actor.status != "ACTIVE"
            or actor.branch_id != branch.branch_id
        ):
            raise ForbiddenError("Manager cannot operate outside their assigned branch")
        if not branch.is_active:
            raise ConflictError("Branch is inactive")

    @staticmethod
    def validate_driver(driver: Driver, branch: Branch, shipment: Shipment) -> None:
        if (
            not isinstance(driver, Driver)
            or driver.role != Role.DRIVER
            or driver.status != "ACTIVE"
            or not (driver.license_number or "").strip()
            or driver.branch_id != branch.branch_id
            or shipment.current_branch_id != branch.branch_id
        ):
            raise ConflictError("Driver is not eligible for this branch shipment")
        if not branch.is_active:
            raise ConflictError("Branch is inactive")
        region = _area(branch.region)
        if (
            not region
            or _area(driver.region) != region
            or _area(shipment.destination_region) != region
        ):
            raise ConflictError(
                "Driver service area does not match the delivery branch and destination"
            )

    @staticmethod
    def validate_destination(source: Branch, destination: Branch) -> None:
        if source.branch_id == destination.branch_id:
            raise ConflictError("Destination must be a different branch")
        if not source.is_active or not destination.is_active:
            raise ConflictError("Transfer branches must be active")
        if not _area(source.region) or not _area(destination.region):
            raise ConflictError("Transfer branches must have configured regions")
