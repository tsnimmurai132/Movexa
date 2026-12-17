"""Branch use cases, with shipment/audit writes in a single transaction."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.modules.branches.models import Branch
from app.modules.branches.policy import BranchPolicy
from app.modules.branches.repository import BranchRepository
from app.modules.branches.schemas import BranchCreateDTO, BranchUpdateDTO
from app.modules.shipments.exceptions import ConcurrentShipmentUpdateError
from app.modules.shipments.models import (
    Shipment,
    ShipmentEvent,
    ShipmentStatus,
    StatusLog,
)
from app.modules.shipments.repository import ShipmentRepository, StatusLogRepository
from app.modules.shipments.validator import TransitionValidator
from app.modules.users.models import Role, User
from app.modules.users.repository import UserRepository


class BranchService:
    def __init__(
        self,
        branches: BranchRepository,
        shipments: ShipmentRepository,
        logs: StatusLogRepository,
        users: UserRepository,
    ):
        if any(repo.db is not shipments.db for repo in (branches, logs, users)):
            raise ValueError("Branch repositories must share a session")
        self.branches, self.shipments, self.logs, self.users = (
            branches,
            shipments,
            logs,
            users,
        )

    def _actor(self, actor_id: int, roles: tuple[Role, ...]) -> User:
        actor = self.users.find_by_id(actor_id)
        if actor is None or actor.status != "ACTIVE" or actor.role not in roles:
            raise ForbiddenError("Actor is not authorized for this branch operation")
        return actor

    def _branch(self, branch_id: int) -> Branch:
        branch = self.branches.find_by_id(branch_id)
        if branch is None:
            raise NotFoundError("Branch not found")
        return branch

    def register_branch(self, data: BranchCreateDTO, actor_id: int) -> Branch:
        self._actor(actor_id, (Role.ADMIN, Role.SUPER_ADMIN))
        if self.branches.find_by_name(data.name) is not None:
            raise ConflictError("Branch name already exists")
        return self.branches.save(Branch(**data.model_dump()))

    def update_branch(
        self, branch_id: int, data: BranchUpdateDTO, actor_id: int
    ) -> Branch:
        self._actor(actor_id, (Role.ADMIN, Role.SUPER_ADMIN))
        branch = self._branch(branch_id)
        changes = data.model_dump(exclude_unset=True)
        if "name" in changes:
            existing = self.branches.find_by_name(changes["name"])
            if existing is not None and existing.branch_id != branch_id:
                raise ConflictError("Branch name already exists")
        for field, value in changes.items():
            setattr(branch, field, value)
        return self.branches.update(branch)

    def list_parcels(
        self,
        branch_id: int,
        actor_id: int,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> list[Shipment]:
        actor = self._actor(actor_id, (Role.BRANCH_MANAGER,))
        branch = self._branch(branch_id)
        BranchPolicy.validate_manager_scope(actor, branch)
        return self.shipments.list_by_branch(branch_id, offset=offset, limit=limit)

    @contextmanager
    def _operation(self) -> Iterator[None]:
        try:
            with self.shipments.transaction():
                yield
        except ConcurrentShipmentUpdateError as exc:
            raise ConflictError(str(exc)) from exc

    def _scoped_shipment(
        self, shipment_id: int, current_user: User
    ) -> tuple[Shipment, Branch, User]:
        actor = self._actor(current_user.user_id, (Role.BRANCH_MANAGER,))
        shipment = self.shipments.find_by_id(shipment_id, for_update=True)
        if shipment is None:
            raise NotFoundError("Shipment not found")
        if shipment.current_branch_id is None:
            raise ForbiddenError("Shipment has no assigned branch")
        branch = self._branch(shipment.current_branch_id)
        BranchPolicy.validate_manager_scope(actor, branch)
        return shipment, branch, actor

    def _record(
        self,
        shipment: Shipment,
        new_status: ShipmentStatus,
        actor: User,
        event: ShipmentEvent,
        note: str | None = None,
    ) -> None:
        old_status = shipment.current_status
        shipment.current_status = new_status
        shipment.updated_at = datetime.now(UTC)
        # SQLAlchemy's existing version_id_col increments the version exactly once.
        self.shipments.update(shipment)
        self.logs.append(
            StatusLog(
                shipment=shipment,
                old_status=old_status,
                new_status=new_status,
                changed_by=actor.user_id,
                event=event,
                note=note,
            )
        )

    def assign_shipment(self, shipment_id: int, current_user: User) -> Shipment:
        """Intake legacy/unmatched shipments without bypassing branch transfers."""
        with self._operation():
            actor = self._actor(current_user.user_id, (Role.BRANCH_MANAGER,))
            if actor.branch_id is None:
                raise ForbiddenError("Manager has no assigned branch")
            branch = self._branch(actor.branch_id)
            BranchPolicy.validate_manager_scope(actor, branch)
            shipment = self.shipments.find_by_id(shipment_id, for_update=True)
            if shipment is None:
                raise NotFoundError("Shipment not found")
            if shipment.current_branch_id is not None:
                raise ConflictError(
                    "Shipment already has an assigned branch; use transfer instead"
                )
            # Unmatched origins can be received manually, but only into the
            # authenticated manager's own branch, never a client-supplied branch.
            shipment.current_branch_id = branch.branch_id
            if shipment.assigned_driver_id is not None:
                driver = self.users.find_by_id(shipment.assigned_driver_id)
                if driver is None:
                    raise ConflictError("Shipment's assigned driver is unavailable")
                BranchPolicy.validate_driver(driver, branch, shipment)
            # Branch intake does not change delivery status. Reuse the existing
            # EDITED audit event so deployed Sprint 3 databases need no migration.
            self._record(
                shipment,
                shipment.current_status,
                actor,
                ShipmentEvent.EDITED,
                f"Shipment assigned to branch {branch.branch_id}",
            )
        return shipment

    def transfer_shipment(
        self, shipment_id: int, to_branch_id: int, current_user: User
    ) -> Shipment:
        with self._operation():
            shipment, source, actor = self._scoped_shipment(shipment_id, current_user)
            destination = self._branch(to_branch_id)
            BranchPolicy.validate_destination(source, destination)
            TransitionValidator.validate(
                shipment.current_status, ShipmentStatus.IN_TRANSIT, actor.role
            )
            shipment.current_branch_id = destination.branch_id
            shipment.assigned_driver_id = None
            self._record(
                shipment, ShipmentStatus.IN_TRANSIT, actor, ShipmentEvent.TRANSFERRED
            )
        return shipment

    def assign_driver(
        self, shipment_id: int, driver_id: int, current_user: User
    ) -> Shipment:
        with self._operation():
            shipment, branch, actor = self._scoped_shipment(shipment_id, current_user)
            driver = self.users.find_by_id(driver_id)
            if driver is None:
                raise NotFoundError("Driver not found")
            BranchPolicy.validate_driver(driver, branch, shipment)
            TransitionValidator.validate(
                shipment.current_status, ShipmentStatus.OUT_FOR_DELIVERY, actor.role
            )
            shipment.assigned_driver_id = driver.user_id
            self._record(
                shipment,
                ShipmentStatus.OUT_FOR_DELIVERY,
                actor,
                ShipmentEvent.DRIVER_ASSIGNED,
            )
        return shipment

    def update_status(
        self,
        shipment_id: int,
        new_status: ShipmentStatus,
        note: str | None,
        current_user: User,
    ) -> Shipment:
        with self._operation():
            shipment, branch, actor = self._scoped_shipment(shipment_id, current_user)
            TransitionValidator.validate(
                shipment.current_status, new_status, actor.role
            )
            if new_status in (
                ShipmentStatus.OUT_FOR_DELIVERY,
                ShipmentStatus.DELIVERED,
                ShipmentStatus.RETURNED,
            ):
                driver = (
                    self.users.find_by_id(shipment.assigned_driver_id)
                    if shipment.assigned_driver_id
                    else None
                )
                if driver is None:
                    raise ConflictError(
                        "An eligible driver must be assigned before delivery"
                    )
                BranchPolicy.validate_driver(driver, branch, shipment)
            self._record(
                shipment, new_status, actor, ShipmentEvent.STATUS_CHANGED, note
            )
        return shipment
