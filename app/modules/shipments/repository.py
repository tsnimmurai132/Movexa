"""Shipment queries and the atomic transaction boundary for shipment use cases."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.modules.shipments.exceptions import (
    ConcurrentShipmentUpdateError,
    DuplicateTrackingIdError,
)
from app.modules.shipments.models import Shipment, StatusLog


class ShipmentRepository:
    def __init__(self, db: Session):
        self.db = db

    @contextmanager
    def transaction(self) -> Iterator[None]:
        # Authentication queries already start the request's session transaction.
        # Commit that transaction only after all use-case writes have succeeded.
        try:
            yield
            self.db.commit()
        except StaleDataError as exc:
            self.db.rollback()
            raise ConcurrentShipmentUpdateError(
                "Shipment changed; reload it and retry the operation"
            ) from exc
        except Exception:
            self.db.rollback()
            raise

    def find_owned(
        self, shipment_id: int, customer_id: int, *, for_update: bool = False
    ) -> Shipment | None:
        query = (
            select(Shipment)
            .where(
                Shipment.shipment_id == shipment_id,
                Shipment.customer_id == customer_id,
            )
            .options(selectinload(Shipment.status_logs))
            .execution_options(populate_existing=True)
        )
        if for_update:
            query = query.with_for_update()
        return self.db.scalar(query)

    def find_by_id(
        self, shipment_id: int, *, for_update: bool = False
    ) -> Shipment | None:
        query = (
            select(Shipment)
            .where(Shipment.shipment_id == shipment_id)
            .options(selectinload(Shipment.status_logs))
            .execution_options(populate_existing=True)
        )
        if for_update:
            query = query.with_for_update()
        return self.db.scalar(query)

    def find_by_tracking_id(self, tracking_id: str) -> Shipment | None:
        return self.db.scalar(
            select(Shipment)
            .where(Shipment.tracking_id == tracking_id)
            .execution_options(populate_existing=True)
        )

    def list_by_branch(
        self, branch_id: int, *, offset: int = 0, limit: int = 100
    ) -> list[Shipment]:
        return list(
            self.db.scalars(
                select(Shipment)
                .where(Shipment.current_branch_id == branch_id)
                .order_by(Shipment.created_at.desc(), Shipment.shipment_id.desc())
                .offset(offset)
                .limit(limit)
                .options(selectinload(Shipment.status_logs))
            )
        )

    def list_owned(
        self, customer_id: int, *, offset: int = 0, limit: int = 100
    ) -> list[Shipment]:
        return list(
            self.db.scalars(
                select(Shipment)
                .where(Shipment.customer_id == customer_id)
                .order_by(Shipment.created_at.desc(), Shipment.shipment_id.desc())
                .offset(offset)
                .limit(limit)
                .options(selectinload(Shipment.status_logs))
            )
        )

    def save(self, shipment: Shipment) -> Shipment:
        self.db.add(shipment)
        try:
            self.db.flush()
        except IntegrityError as exc:
            diagnostics = getattr(exc.orig, "diag", None)
            if (
                getattr(diagnostics, "constraint_name", None)
                == "uq_shipments_tracking_id"
                or str(exc.orig) == "UNIQUE constraint failed: shipments.tracking_id"
            ):
                raise DuplicateTrackingIdError("Tracking ID already exists") from exc
            raise
        return shipment

    def update(self, shipment: Shipment) -> Shipment:
        return self.save(shipment)


class StatusLogRepository:
    def __init__(self, db: Session):
        self.db = db

    def append(self, event: StatusLog) -> StatusLog:
        self.db.add(event)
        self.db.flush()
        return event

    def list_by_shipment(self, shipment_id: int) -> list[StatusLog]:
        return list(
            self.db.scalars(
                select(StatusLog)
                .where(StatusLog.shipment_id == shipment_id)
                .order_by(StatusLog.changed_at, StatusLog.log_id)
            )
        )
