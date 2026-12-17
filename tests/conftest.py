from collections.abc import Generator
from itertools import count

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

TEST_PASSWORD = "Sprint1-test-password!"


@pytest.fixture(scope="session")
def password_hash() -> str:
    from pwdlib import PasswordHash

    return PasswordHash.recommended().hash(TEST_PASSWORD)


@pytest.fixture
def db(monkeypatch) -> Generator[Session, None, None]:
    # Configure the application before importing it; tests never connect to .env's DB.
    monkeypatch.setenv("DATABASE_URL", "sqlite+pysqlite:///:memory:")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    monkeypatch.setenv(
        "SECRET_KEY", "sprint1-test-only-signing-key-with-at-least-32-bytes"
    )
    from app.core.database import Base
    from app.modules.payments import models as _payments  # noqa: F401
    from app.modules.shipments import models as _shipments  # noqa: F401
    from app.modules.users import models as _models  # noqa: F401

    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            yield session
    finally:
        engine.dispose()


@pytest.fixture
def branch(db):
    from app.modules.branches.models import Branch
    from app.modules.branches.repository import BranchRepository

    return BranchRepository(db).save(Branch(name="Main Branch", location="Dubai"))


@pytest.fixture
def make_user(db, branch, password_hash):
    from app.modules.users.models import (
        STAFF_ROLES,
        Admin,
        BranchManager,
        Customer,
        Driver,
        Role,
        SuperAdmin,
    )
    from app.modules.users.repository import UserRepository

    classes = {
        Role.SUPER_ADMIN: SuperAdmin,
        Role.ADMIN: Admin,
        Role.BRANCH_MANAGER: BranchManager,
        Role.DRIVER: Driver,
        Role.CUSTOMER: Customer,
    }
    identifiers = count(1)

    def create(role="CUSTOMER", **attributes):
        role = Role(role)
        fields = {
            "full_name": "Test User",
            "email": f"user{next(identifiers)}@example.com",
            "phone": "+971 501234567",
            "password_hash": password_hash,
        }
        if role in STAFF_ROLES:
            fields["branch_id"] = branch.branch_id
        fields.update(attributes)
        return UserRepository(db).save(classes[role](**fields))

    return create


@pytest.fixture
def client(db):
    from app.core.database import get_db
    from app.main import app

    def override_db():
        yield db

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


@pytest.fixture
def authorization(client):
    def headers(user):
        response = client.post(
            "/api/auth/login",
            json={"email": user.email, "password": TEST_PASSWORD},
        )
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return headers


@pytest.fixture
def registration_data():
    return {
        "full_name": "New Customer",
        "email": "customer@example.com",
        "phone": "+971 501234567",
        "password": TEST_PASSWORD,
    }


@pytest.fixture
def make_parcel(db, make_user, branch):
    """Existing intake data used to exercise branch operations and tracking."""
    from decimal import Decimal

    from app.modules.shipments.models import (
        Shipment,
        ShipmentEvent,
        ShipmentStatus,
        ShipmentType,
        StatusLog,
    )

    customer = make_user()
    identifiers = count(1)
    branch.region = "Dubai"
    db.commit()

    def create(**attributes):
        fields = {
            "tracking_id": f"MVX-SPRINT3-{next(identifiers)}",
            "customer_id": customer.user_id,
            "sender_name": "Private Sender",
            "sender_phone": "+971501234567",
            "receiver_name": "Private Receiver",
            "receiver_phone": "+971509876543",
            "pickup_address": "Private apartment 123",
            "delivery_address": "Private apartment 456",
            "origin_region": "Dubai",
            "destination_region": "Dubai",
            "weight_kg": Decimal(2),
            "shipment_type": ShipmentType.STANDARD,
            "cost": Decimal("30.00"),
            "currency": "AED",
            "current_status": ShipmentStatus.CREATED,
            "current_branch_id": branch.branch_id,
        }
        fields.update(attributes)
        shipment = Shipment(**fields)
        db.add(shipment)
        db.flush()
        db.add(
            StatusLog(
                shipment=shipment,
                old_status=None,
                new_status=shipment.current_status,
                changed_by=customer.user_id,
                event=ShipmentEvent.CREATED,
                note="Private instructions: phone +971501234567, door code 1234",
            )
        )
        db.commit()
        return shipment

    return create
