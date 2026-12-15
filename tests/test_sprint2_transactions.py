"""Atomic writes, database conflict translation, and stale-write protection."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


@pytest.fixture
def shipment_context(db, make_user):
    from app.modules.payments.repository import PaymentRepository
    from app.modules.payments.service import MockPaymentService
    from app.modules.shipments.pricing import PricingService
    from app.modules.shipments.repository import ShipmentRepository, StatusLogRepository
    from app.modules.shipments.schemas import CreateDTO
    from app.modules.shipments.service import ShipmentService
    from app.modules.shipments.tracking import TrackingIdGenerator

    customer = make_user()
    repository, logs = ShipmentRepository(db), StatusLogRepository(db)
    tracking = TrackingIdGenerator()
    payments = PaymentRepository(db)
    return SimpleNamespace(
        customer_id=customer.user_id,
        repository=repository,
        logs=logs,
        tracking=tracking,
        service=ShipmentService(repository, logs, PricingService(), tracking),
        payments=payments,
        payment_service=MockPaymentService(repository, payments),
        data=CreateDTO(
            sender_name="Sender Customer",
            sender_phone="+971 501234567",
            receiver_name="Receiver Customer",
            receiver_phone="+971 509876543",
            pickup_address="Dubai Marina",
            delivery_address="Business Bay Dubai",
            origin_region="Dubai",
            destination_region="Dubai",
            weight_kg="2",
        ),
    )


def test_tracking_collision_retries_without_orphan_history(
    db, shipment_context, monkeypatch
):
    from app.modules.shipments.models import Shipment, StatusLog

    context = shipment_context
    existing = context.service.create_shipment(context.data, context.customer_id)
    generate = Mock(side_effect=[existing.tracking_id, "MVX-AFTER-COLLISION"])
    monkeypatch.setattr(context.tracking, "generate", generate)
    created = context.service.create_shipment(context.data, context.customer_id)
    assert created.tracking_id == "MVX-AFTER-COLLISION"
    assert generate.call_count == 2
    assert db.scalar(select(func.count()).select_from(Shipment)) == 2
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 2
    assert len(created.status_logs) == 1


def test_exhausted_tracking_collision_is_bounded_and_session_remains_usable(
    db, shipment_context, monkeypatch
):
    from app.core.errors import ConflictError
    from app.modules.shipments.models import Shipment, StatusLog
    from app.modules.shipments.service import MAX_TRACKING_ATTEMPTS

    context = shipment_context
    existing = context.service.create_shipment(context.data, context.customer_id)
    generate = Mock(return_value=existing.tracking_id)
    monkeypatch.setattr(context.tracking, "generate", generate)
    with pytest.raises(ConflictError, match="tracking ID"):
        context.service.create_shipment(context.data, context.customer_id)
    assert generate.call_count == MAX_TRACKING_ATTEMPTS
    assert db.scalar(select(func.count()).select_from(Shipment)) == 1
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 1
    generate.return_value = "MVX-RETRY-SUCCEEDED"
    assert (
        context.service.create_shipment(context.data, context.customer_id).tracking_id
        == "MVX-RETRY-SUCCEEDED"
    )


def test_create_rolls_back_shipment_and_initial_log_when_audit_write_fails(
    db, shipment_context, monkeypatch
):
    from app.modules.shipments.models import Shipment, StatusLog

    context = shipment_context
    append = context.logs.append

    def append_then_fail(event):
        append(event)
        raise RuntimeError("audit storage unavailable")

    monkeypatch.setattr(context.logs, "append", append_then_fail)
    with pytest.raises(RuntimeError, match="audit storage unavailable"):
        context.service.create_shipment(context.data, context.customer_id)
    assert db.scalar(select(func.count()).select_from(Shipment)) == 0
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 0
    monkeypatch.setattr(context.logs, "append", append)
    created = context.service.create_shipment(context.data, context.customer_id)
    assert len(created.status_logs) == 1


@pytest.mark.parametrize("operation", ["edit", "cancel"])
def test_edit_and_cancel_rollback_both_shipment_and_audit_write(
    db, shipment_context, monkeypatch, operation
):
    from app.modules.shipments.models import Shipment, ShipmentStatus, StatusLog
    from app.modules.shipments.schemas import UpdateDTO

    context = shipment_context
    shipment = context.service.create_shipment(context.data, context.customer_id)
    identifier, original_version = shipment.shipment_id, shipment.version_id
    append = context.logs.append

    def append_then_fail(event):
        append(event)
        raise RuntimeError("audit storage unavailable")

    monkeypatch.setattr(context.logs, "append", append_then_fail)
    with pytest.raises(RuntimeError, match="audit storage unavailable"):
        if operation == "edit":
            context.service.edit_order(
                identifier, UpdateDTO(weight_kg="5"), context.customer_id
            )
        else:
            context.service.cancel_order(identifier, context.customer_id)
    reloaded = db.get(Shipment, identifier)
    assert reloaded.current_status == ShipmentStatus.CREATED
    assert reloaded.weight_kg == Decimal(2) and reloaded.cost == Decimal("30.00")
    assert reloaded.version_id == original_version
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 1


@pytest.mark.parametrize("success", [True, False])
def test_payment_and_shipment_update_rollback_together_on_payment_storage_failure(
    db, shipment_context, monkeypatch, success
):
    from app.modules.payments.models import PaymentTransaction
    from app.modules.shipments.models import PaymentState, Shipment

    context = shipment_context
    shipment = context.service.create_shipment(context.data, context.customer_id)
    identifier, original_version = shipment.shipment_id, shipment.version_id
    save = context.payments.save

    def save_then_fail(payment):
        save(payment)
        raise RuntimeError("payment storage unavailable")

    monkeypatch.setattr(context.payments, "save", save_then_fail)
    with pytest.raises(RuntimeError, match="payment storage unavailable"):
        context.payment_service.pay(identifier, context.customer_id, success)
    restored = db.get(Shipment, identifier)
    assert restored.payment_state == PaymentState.UNPAID
    assert restored.version_id == original_version
    assert db.scalar(select(func.count()).select_from(PaymentTransaction)) == 0
    monkeypatch.setattr(context.payments, "save", save)
    assert (
        context.payment_service.pay(identifier, context.customer_id).status == "SUCCESS"
    )


def test_successful_payment_record_blocks_payment_even_if_state_is_inconsistent(
    db, shipment_context
):
    from app.core.errors import ConflictError
    from app.modules.payments.models import PaymentStatus, PaymentTransaction

    context = shipment_context
    shipment = context.service.create_shipment(context.data, context.customer_id)
    db.add(
        PaymentTransaction(
            shipment_id=shipment.shipment_id,
            amount=shipment.cost,
            currency=shipment.currency,
            status=PaymentStatus.SUCCESS,
            reference="MOCK-PERSISTED-SUCCESS",
        )
    )
    db.commit()
    with pytest.raises(ConflictError, match="already been paid"):
        context.payment_service.pay(shipment.shipment_id, context.customer_id)
    assert db.scalar(select(func.count()).select_from(PaymentTransaction)) == 1


def test_optimistic_version_rejects_a_stale_shipment_write(db, shipment_context):
    from app.modules.shipments.exceptions import ConcurrentShipmentUpdateError
    from app.modules.shipments.models import Shipment, ShipmentStatus
    from app.modules.shipments.repository import ShipmentRepository

    context = shipment_context
    created = context.service.create_shipment(context.data, context.customer_id)
    identifier = created.shipment_id
    with Session(db.get_bind(), expire_on_commit=False) as other:
        latest = other.get(Shipment, identifier)
        latest.current_status = ShipmentStatus.PICKED_UP
        other.commit()
        with (
            pytest.raises(ConcurrentShipmentUpdateError, match="Shipment changed"),
            context.repository.transaction(),
        ):
            created.delivery_address = "Stale edit after pickup"
            context.repository.update(created)
        db.expire_all()
        restored = ShipmentRepository(db).find_owned(identifier, context.customer_id)
        assert restored.current_status == ShipmentStatus.PICKED_UP
        assert restored.delivery_address == context.data.delivery_address


@pytest.mark.parametrize("success", [True, False])
def test_payment_uses_current_price_after_previous_request_edited_it(
    db, shipment_context, success
):
    from app.modules.shipments.schemas import UpdateDTO

    context = shipment_context
    created = context.service.create_shipment(context.data, context.customer_id)
    identifier = created.shipment_id
    with Session(db.get_bind(), expire_on_commit=False) as other:
        from app.modules.shipments.pricing import PricingService
        from app.modules.shipments.repository import (
            ShipmentRepository,
            StatusLogRepository,
        )
        from app.modules.shipments.service import ShipmentService
        from app.modules.shipments.tracking import TrackingIdGenerator

        service = ShipmentService(
            ShipmentRepository(other),
            StatusLogRepository(other),
            PricingService(),
            TrackingIdGenerator(),
        )
        service.edit_order(identifier, UpdateDTO(weight_kg="6"), context.customer_id)
    # This session still caches the original amount; owned reads must refresh it.
    assert created.cost == Decimal("30.00")
    payment = context.payment_service.pay(identifier, context.customer_id, success)
    assert payment.amount == Decimal("50.00")


@pytest.mark.parametrize(
    "constraint",
    ["uq_payment_success_per_shipment", "uq_payment_transactions_reference"],
)
def test_precise_postgres_payment_conflicts_are_translated_without_queries(
    db, constraint
):
    from app.modules.payments.exceptions import (
        DuplicatePaymentReferenceError,
        DuplicateSuccessfulPaymentError,
    )
    from app.modules.payments.models import PaymentTransaction
    from app.modules.payments.repository import PaymentRepository

    database_error = Exception("duplicate key value violates unique constraint")
    database_error.diag = SimpleNamespace(constraint_name=constraint)
    session = Mock()
    session.flush.side_effect = IntegrityError("INSERT", {}, database_error)
    expected = (
        DuplicateSuccessfulPaymentError
        if constraint == "uq_payment_success_per_shipment"
        else DuplicatePaymentReferenceError
    )
    with pytest.raises(expected):
        PaymentRepository(session).save(PaymentTransaction())
    session.scalar.assert_not_called()
    # The enclosing shipment transaction is responsible for rollback.
    session.commit.assert_not_called()


def test_unrelated_shipment_integrity_error_is_not_retried_as_tracking_collision(
    shipment_context, monkeypatch
):
    context = shipment_context
    failure = IntegrityError("INSERT", {}, Exception("foreign key constraint failed"))
    save = Mock(side_effect=failure)
    monkeypatch.setattr(context.repository, "save", save)
    with pytest.raises(IntegrityError):
        context.service.create_shipment(context.data, context.customer_id)
    assert save.call_count == 1
