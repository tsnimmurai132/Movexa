"""Origin-based shipment routing and manager intake of unassigned parcels."""

from unittest.mock import Mock

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session


@pytest.fixture
def creation_data():
    return {
        "sender_name": "Sender Customer",
        "sender_phone": "+971501234567",
        "receiver_name": "Receiver Customer",
        "receiver_phone": "+971509876543",
        "pickup_address": "Marina Building 1",
        "delivery_address": "Business Bay Building 2",
        "origin_region": "  dUbAi  ",
        "destination_region": "Dubai",
        "weight_kg": "2.000",
        "shipment_type": "STANDARD",
    }


@pytest.mark.parametrize("match_field", ["region", "location"])
def test_creation_assigns_active_branch_matching_origin(
    client, db, branch, make_user, authorization, creation_data, match_field
):
    from app.modules.shipments.models import Shipment

    branch.region, branch.location = "Sharjah", "Warehouse 1"
    setattr(branch, match_field, "  DUBAI  ")
    db.commit()
    response = client.post(
        "/api/shipments", headers=authorization(make_user()), json=creation_data
    )
    assert response.status_code == 201, response.text
    shipment = db.get(Shipment, response.json()["shipment_id"])
    assert shipment.current_branch_id == branch.branch_id
    assert shipment.current_status.value == "CREATED"
    assert shipment.assigned_driver_id is None
    assert len(shipment.status_logs) == 1
    manager_headers = authorization(make_user("BRANCH_MANAGER"))
    parcels = client.get(
        f"/branches/{branch.branch_id}/parcels", headers=manager_headers
    ).json()
    assert [parcel["shipment_id"] for parcel in parcels] == [shipment.shipment_id]


def test_creation_prefers_region_then_lowest_branch_id(
    client, db, branch, make_user, authorization, creation_data
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import Shipment

    # The legacy main branch matches by location and has the lowest ID.
    first = Branch(name="Region Hub 1", location="Warehouse 1", region="Dubai")
    second = Branch(name="Region Hub 2", location="Warehouse 2", region="Dubai")
    db.add_all([first, second])
    db.commit()
    response = client.post(
        "/api/shipments", headers=authorization(make_user()), json=creation_data
    )
    assert response.status_code == 201, response.text
    assert (
        db.get(Shipment, response.json()["shipment_id"]).current_branch_id
        == first.branch_id
    )
    assert first.branch_id < second.branch_id
    assert branch.branch_id < first.branch_id


@pytest.mark.parametrize("kind", ["no_match", "inactive"])
def test_creation_without_an_active_matching_branch_stays_unassigned(
    client, db, branch, make_user, authorization, creation_data, kind
):
    from app.modules.shipments.models import Shipment

    if kind == "inactive":
        branch.is_active = False
    else:
        branch.location, branch.region = "Sharjah", "Sharjah"
    db.commit()
    response = client.post(
        "/api/shipments", headers=authorization(make_user()), json=creation_data
    )
    assert response.status_code == 201, response.text
    assert db.get(Shipment, response.json()["shipment_id"]).current_branch_id is None


def test_creation_ignores_inactive_region_match_and_uses_active_location(
    client, db, branch, make_user, authorization, creation_data
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import Shipment

    db.add(
        Branch(name="Inactive Hub", region="Dubai", location="Depot", is_active=False)
    )
    db.commit()
    response = client.post(
        "/api/shipments", headers=authorization(make_user()), json=creation_data
    )
    assert response.status_code == 201, response.text
    assert (
        db.get(Shipment, response.json()["shipment_id"]).current_branch_id
        == branch.branch_id
    )


def test_creation_retries_branch_lookup_after_tracking_collision(
    db, make_user, creation_data, monkeypatch
):
    from app.modules.branches.repository import BranchRepository
    from app.modules.shipments.pricing import PricingService
    from app.modules.shipments.repository import ShipmentRepository, StatusLogRepository
    from app.modules.shipments.schemas import CreateDTO
    from app.modules.shipments.service import ShipmentService
    from app.modules.shipments.tracking import TrackingIdGenerator

    customer = make_user()
    branches = BranchRepository(db)
    tracking = TrackingIdGenerator()
    service = ShipmentService(
        ShipmentRepository(db),
        StatusLogRepository(db),
        PricingService(),
        tracking,
        branches,
    )
    data = CreateDTO(**creation_data)
    first = service.create_shipment(data, customer.user_id)
    lookup = Mock(wraps=branches.find_for_origin_region)
    monkeypatch.setattr(branches, "find_for_origin_region", lookup)
    monkeypatch.setattr(
        tracking, "generate", Mock(side_effect=[first.tracking_id, "MVX-NEW-BRANCH"])
    )
    second = service.create_shipment(data, customer.user_id)
    assert lookup.call_count == 2
    assert second.current_branch_id == first.current_branch_id


@pytest.mark.parametrize("prefix", ["", "/api"])
def test_manager_assigns_existing_unassigned_shipment_to_own_branch(
    client, db, branch, make_user, make_parcel, authorization, prefix
):
    from app.modules.shipments.models import ShipmentStatus, StatusLog

    manager = make_user("BRANCH_MANAGER")
    shipment = make_parcel(
        current_branch_id=None,
        origin_region="Unmapped Region",
        current_status=ShipmentStatus.RECEIVED_AT_BRANCH,
    )
    version = shipment.version_id
    headers = authorization(manager)
    response = client.post(
        f"{prefix}/branches/assign-shipment",
        headers=headers,
        json={"shipment_id": shipment.shipment_id},
    )
    assert response.status_code == 200, response.text
    assert response.json()["current_branch_id"] == branch.branch_id
    assert response.json()["current_status"] == "RECEIVED_AT_BRANCH"
    assert response.json()["assigned_driver_id"] is None
    assert response.json()["version_id"] == version + 1
    logs = list(
        db.scalars(
            select(StatusLog)
            .where(StatusLog.shipment_id == shipment.shipment_id)
            .order_by(StatusLog.log_id)
        )
    )
    assert len(logs) == 2
    assert logs[-1].event.value == "EDITED"
    assert (
        logs[-1].old_status == logs[-1].new_status == ShipmentStatus.RECEIVED_AT_BRANCH
    )
    assert logs[-1].changed_by == manager.user_id
    assert logs[-1].note == f"Shipment assigned to branch {branch.branch_id}"
    listed = client.get(f"/branches/{branch.branch_id}/parcels", headers=headers)
    assert listed.json()[0]["shipment_id"] == shipment.shipment_id
    public = client.get(f"/tracking/{shipment.tracking_id}")
    assert public.json()["history"][-1]["note"] is None
    assert "assigned to branch" not in public.text


@pytest.mark.parametrize("role", ["CUSTOMER", "DRIVER", "ADMIN", "SUPER_ADMIN"])
def test_only_branch_managers_can_assign_unassigned_shipments(
    client, make_user, make_parcel, authorization, role
):
    shipment = make_parcel(current_branch_id=None)
    response = client.post(
        "/branches/assign-shipment",
        headers=authorization(make_user(role)),
        json={"shipment_id": shipment.shipment_id},
    )
    assert response.status_code == 403
    assert shipment.current_branch_id is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"shipment_id": 0},
        {"shipment_id": -1},
        {"shipment_id": "invalid"},
        {"shipment_id": 1, "branch_id": 99},
        {"shipment_id": 1, "to_branch_id": 99},
    ],
)
def test_assignment_validates_id_and_forbids_client_selected_branch(
    client, make_user, authorization, payload
):
    response = client.post(
        "/branches/assign-shipment",
        headers=authorization(make_user("BRANCH_MANAGER")),
        json=payload,
    )
    assert response.status_code == 422


def test_assignment_requires_authentication_and_missing_shipment_is_404(
    client, make_user, authorization
):
    assert (
        client.post("/branches/assign-shipment", json={"shipment_id": 99}).status_code
        == 401
    )
    response = client.post(
        "/branches/assign-shipment",
        headers=authorization(make_user("BRANCH_MANAGER")),
        json={"shipment_id": 999999},
    )
    assert response.status_code == 404


@pytest.mark.parametrize("own_branch", [True, False])
def test_assignment_cannot_replace_an_existing_branch(
    client, db, branch, make_user, make_parcel, authorization, own_branch
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import StatusLog

    other = Branch(name="Other", region="Sharjah", location="Sharjah")
    db.add(other)
    db.commit()
    expected_id = branch.branch_id if own_branch else other.branch_id
    shipment = make_parcel(current_branch_id=expected_id)
    version = shipment.version_id
    response = client.post(
        "/branches/assign-shipment",
        headers=authorization(make_user("BRANCH_MANAGER")),
        json={"shipment_id": shipment.shipment_id},
    )
    assert response.status_code == 409
    assert "transfer" in response.json()["detail"]
    assert shipment.current_branch_id == expected_id
    assert shipment.version_id == version
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 1


def test_assignment_to_inactive_branch_is_rejected(
    client, db, branch, make_user, make_parcel, authorization
):
    shipment = make_parcel(current_branch_id=None)
    headers = authorization(make_user("BRANCH_MANAGER"))
    branch.is_active = False
    db.commit()
    response = client.post(
        "/branches/assign-shipment",
        headers=headers,
        json={"shipment_id": shipment.shipment_id},
    )
    assert response.status_code == 409
    assert shipment.current_branch_id is None


@pytest.mark.parametrize("operation", ["transfer", "driver"])
def test_assigned_legacy_shipment_can_use_existing_branch_operations(
    client, db, make_user, make_parcel, authorization, operation
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import ShipmentStatus

    destination = Branch(name="Destination", region="Abu Dhabi", location="Abu Dhabi")
    db.add(destination)
    db.commit()
    shipment = make_parcel(
        current_branch_id=None, current_status=ShipmentStatus.RECEIVED_AT_BRANCH
    )
    headers = authorization(make_user("BRANCH_MANAGER"))
    intake = client.post(
        "/branches/assign-shipment",
        headers=headers,
        json={"shipment_id": shipment.shipment_id},
    )
    assert intake.status_code == 200, intake.text
    if operation == "transfer":
        response = client.post(
            "/branches/transfer",
            headers=headers,
            json={
                "shipment_id": shipment.shipment_id,
                "to_branch_id": destination.branch_id,
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["current_branch_id"] == destination.branch_id
    else:
        driver = make_user("DRIVER", region="Dubai", license_number="DXB-1234")
        response = client.post(
            "/branches/assign-driver",
            headers=headers,
            json={
                "shipment_id": shipment.shipment_id,
                "driver_id": driver.user_id,
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["assigned_driver_id"] == driver.user_id


def test_assignment_rolls_back_branch_version_and_audit_on_failure(
    db, make_user, make_parcel, monkeypatch
):
    from app.modules.branches.deps import get_branch_service
    from app.modules.shipments.models import Shipment, StatusLog

    manager = make_user("BRANCH_MANAGER")
    shipment = make_parcel(current_branch_id=None)
    identifier, version = shipment.shipment_id, shipment.version_id
    service = get_branch_service(db)
    append = service.logs.append

    def fail_after_append(log):
        append(log)
        raise RuntimeError("audit storage unavailable")

    monkeypatch.setattr(service.logs, "append", fail_after_append)
    with pytest.raises(RuntimeError, match="audit storage unavailable"):
        service.assign_shipment(identifier, manager)
    restored = db.get(Shipment, identifier)
    assert restored.current_branch_id is None
    assert restored.version_id == version
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 1


def test_concurrent_intake_cannot_overwrite_another_branch_assignment(
    db, make_user, make_parcel, monkeypatch
):
    from app.core.errors import ConflictError
    from app.modules.branches.deps import get_branch_service
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import Shipment, StatusLog

    manager = make_user("BRANCH_MANAGER")
    other = Branch(name="Other", region="Dubai", location="Dubai")
    db.add(other)
    db.commit()
    other_id = other.branch_id
    shipment = make_parcel(current_branch_id=None)
    identifier = shipment.shipment_id
    service = get_branch_service(db)
    find = service.shipments.find_by_id

    def concurrent_assign(*args, **kwargs):
        stale = find(*args, **kwargs)
        with Session(db.get_bind()) as competitor:
            latest = competitor.get(Shipment, identifier)
            latest.current_branch_id = other_id
            competitor.commit()
        return stale

    monkeypatch.setattr(service.shipments, "find_by_id", concurrent_assign)
    with pytest.raises(ConflictError, match="Shipment changed"):
        service.assign_shipment(identifier, manager)
    db.expire_all()
    assert db.get(Shipment, identifier).current_branch_id == other_id
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 1


@pytest.mark.parametrize("eligible", [True, False])
def test_intake_preserves_only_an_eligible_existing_driver(
    client, db, make_user, make_parcel, authorization, eligible
):
    from app.modules.shipments.models import Shipment

    driver = make_user(
        "DRIVER", region="Dubai" if eligible else "Sharjah", license_number="DXB-1"
    )
    shipment = make_parcel(current_branch_id=None, assigned_driver_id=driver.user_id)
    identifier = shipment.shipment_id
    response = client.post(
        "/branches/assign-shipment",
        headers=authorization(make_user("BRANCH_MANAGER")),
        json={"shipment_id": identifier},
    )
    assert response.status_code == (200 if eligible else 409), response.text
    restored = db.get(Shipment, identifier)
    assert restored.assigned_driver_id == driver.user_id
    assert (restored.current_branch_id is not None) == eligible
