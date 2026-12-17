"""Authorization, branch scope, operational lifecycle, and atomic audit writes."""

import pytest
from sqlalchemy import func, select


@pytest.fixture
def branch_service(db):
    from app.modules.branches.deps import get_branch_service

    return get_branch_service(db)


@pytest.mark.parametrize("role", ["ADMIN", "SUPER_ADMIN"])
@pytest.mark.parametrize("prefix", ["", "/api"])
def test_admin_can_register_and_partially_update_branch(
    client,
    make_user,
    authorization,
    role,
    prefix,
):
    headers = authorization(make_user(role))
    created = client.post(
        f"{prefix}/branches",
        headers=headers,
        json={
            "name": "  Abu Dhabi Hub  ",
            "location": " Mussafah ",
            "region": " Abu Dhabi ",
        },
    )
    assert created.status_code == 201, created.text
    branch = created.json()
    assert branch["name"] == "Abu Dhabi Hub" and branch["region"] == "Abu Dhabi"
    assert branch["is_active"] is True
    updated = client.put(
        f"{prefix}/branches/{branch['branch_id']}",
        headers=headers,
        json={"is_active": False},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["is_active"] is False
    assert updated.json()["location"] == "Mussafah"


@pytest.mark.parametrize("role", ["BRANCH_MANAGER", "DRIVER", "CUSTOMER"])
def test_branch_admin_endpoints_reject_non_admins(
    client, branch, make_user, authorization, role
):
    headers = authorization(make_user(role))
    assert (
        client.post(
            "/branches",
            headers=headers,
            json={
                "name": "Unauthorized",
                "location": "Dubai",
                "region": "Dubai",
            },
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/branches/{branch.branch_id}", headers=headers, json={"is_active": False}
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "body", [{}, {"name": None}, {"name": " "}, {"region": "x" * 101}, {"staff": []}]
)
def test_branch_updates_reject_empty_null_or_invalid_changes(
    client, branch, make_user, authorization, body
):
    response = client.put(
        f"/branches/{branch.branch_id}",
        json=body,
        headers=authorization(make_user("ADMIN")),
    )
    assert response.status_code == 422


def test_branch_names_conflict_and_missing_branch_is_404(
    client, branch, make_user, authorization
):
    headers = authorization(make_user("ADMIN"))
    assert (
        client.post(
            "/branches",
            headers=headers,
            json={
                "name": " main branch ",
                "location": "Elsewhere",
                "region": "Dubai",
            },
        ).status_code
        == 409
    )
    assert (
        client.put(
            "/branches/999999", headers=headers, json={"region": "Dubai"}
        ).status_code
        == 404
    )


def test_manager_lists_only_own_branch_with_pagination(
    client, db, branch, make_user, make_parcel, authorization
):
    from app.modules.branches.models import Branch

    manager = make_user("BRANCH_MANAGER")
    first, second = make_parcel(), make_parcel()
    other = Branch(name="Other", location="Sharjah", region="Sharjah")
    db.add(other)
    db.commit()
    make_parcel(current_branch_id=other.branch_id)
    headers = authorization(manager)
    listed = client.get(f"/branches/{branch.branch_id}/parcels", headers=headers)
    assert listed.status_code == 200, listed.text
    assert [row["shipment_id"] for row in listed.json()] == [
        second.shipment_id,
        first.shipment_id,
    ]
    assert listed.json()[0]["current_branch_id"] == branch.branch_id
    page = client.get(
        f"/branches/{branch.branch_id}/parcels",
        headers=headers,
        params={"offset": 1, "limit": 1},
    )
    assert [row["shipment_id"] for row in page.json()] == [first.shipment_id]
    assert (
        client.get(f"/branches/{other.branch_id}/parcels", headers=headers).status_code
        == 403
    )
    assert (
        client.get(
            f"/branches/{branch.branch_id}/parcels",
            headers=headers,
            params={"limit": 101},
        ).status_code
        == 422
    )


def _requests(branch_id=1, shipment_id=1):
    return [
        ("GET", f"/branches/{branch_id}/parcels", None),
        (
            "POST",
            "/branches/transfer",
            {"shipment_id": shipment_id, "to_branch_id": branch_id},
        ),
        (
            "POST",
            "/branches/assign-driver",
            {"shipment_id": shipment_id, "driver_id": 1},
        ),
        (
            "PATCH",
            f"/branches/shipments/{shipment_id}/status",
            {"new_status": "PICKED_UP"},
        ),
    ]


@pytest.mark.parametrize("role", ["ADMIN", "SUPER_ADMIN", "DRIVER", "CUSTOMER"])
def test_operational_endpoints_require_manager(client, make_user, authorization, role):
    headers = authorization(make_user(role))
    for method, path, body in _requests():
        assert (
            client.request(method, path, headers=headers, json=body).status_code == 403
        )


def test_all_protected_endpoints_require_authentication(client):
    requests = _requests() + [
        ("POST", "/branches", {"name": "Test", "location": "Dubai", "region": "Dubai"}),
        ("PUT", "/branches/1", {"is_active": False}),
    ]
    for method, path, body in requests:
        assert client.request(method, path, json=body).status_code == 401


def test_transfer_receive_assign_deliver_and_public_history(
    client,
    db,
    branch,
    make_user,
    make_parcel,
    authorization,
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import ShipmentStatus, StatusLog

    source_manager = make_user("BRANCH_MANAGER")
    destination = Branch(name="Destination", location="Abu Dhabi", region="Abu Dhabi")
    db.add(destination)
    db.commit()
    manager = make_user("BRANCH_MANAGER", branch_id=destination.branch_id)
    driver = make_user(
        "DRIVER",
        branch_id=destination.branch_id,
        region=" abu dhabi ",
        license_number="UAE-123",
    )
    previous_driver = make_user("DRIVER", region="Dubai", license_number="UAE-OLD")
    shipment = make_parcel(
        current_status=ShipmentStatus.RECEIVED_AT_BRANCH,
        destination_region="Abu Dhabi",
        assigned_driver_id=previous_driver.user_id,
    )
    version = shipment.version_id
    before = shipment.updated_at
    moved = client.post(
        "/branches/transfer",
        headers=authorization(source_manager),
        json={
            "shipment_id": shipment.shipment_id,
            "to_branch_id": destination.branch_id,
        },
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["current_status"] == "IN_TRANSIT"
    assert moved.json()["current_branch_id"] == destination.branch_id
    assert moved.json()["assigned_driver_id"] is None
    assert moved.json()["version_id"] == version + 1
    assert shipment.updated_at.replace(tzinfo=None) >= before.replace(tzinfo=None)
    assert (
        client.get(
            f"/branches/{branch.branch_id}/parcels",
            headers=authorization(source_manager),
        ).json()
        == []
    )
    headers = authorization(manager)
    received = client.patch(
        f"/branches/shipments/{shipment.shipment_id}/status",
        headers=headers,
        json={"new_status": "RECEIVED_AT_BRANCH", "note": "Internal desk 123"},
    )
    assert received.status_code == 200, received.text
    assigned = client.post(
        "/branches/assign-driver",
        headers=headers,
        json={
            "shipment_id": shipment.shipment_id,
            "driver_id": driver.user_id,
        },
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["assigned_driver_id"] == driver.user_id
    assert assigned.json()["current_status"] == "OUT_FOR_DELIVERY"
    delivered = client.patch(
        f"/branches/shipments/{shipment.shipment_id}/status",
        headers=headers,
        json={"new_status": "DELIVERED", "note": "Private Receiver phone 123"},
    )
    assert delivered.status_code == 200, delivered.text
    assert delivered.json()["version_id"] == version + 4
    logs = list(
        db.scalars(
            select(StatusLog)
            .where(StatusLog.shipment_id == shipment.shipment_id)
            .order_by(StatusLog.log_id)
        )
    )
    assert [log.event.value for log in logs] == [
        "CREATED",
        "TRANSFERRED",
        "STATUS_CHANGED",
        "DRIVER_ASSIGNED",
        "STATUS_CHANGED",
    ]
    assert logs[1].changed_by == source_manager.user_id
    assert logs[-1].changed_by == manager.user_id
    assert logs[-1].note == "Private Receiver phone 123"
    public = client.get(f"/tracking/{shipment.tracking_id}")
    assert public.json()["current_status"] == "DELIVERED"
    assert len(public.json()["history"]) == 5
    assert "Private" not in public.text and "Internal desk" not in public.text


@pytest.mark.parametrize("operation", ["transfer", "assign", "status"])
def test_wrong_branch_manager_cannot_mutate_parcel(
    client, db, make_user, make_parcel, authorization, operation
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import ShipmentStatus

    other = Branch(name="Other", location="Dubai", region="Dubai")
    db.add(other)
    db.commit()
    manager = make_user("BRANCH_MANAGER", branch_id=other.branch_id)
    driver = make_user("DRIVER", region="Dubai", license_number="UAE-1")
    shipment = make_parcel(current_status=ShipmentStatus.RECEIVED_AT_BRANCH)
    requests = {
        "transfer": (
            "POST",
            "/branches/transfer",
            {"shipment_id": shipment.shipment_id, "to_branch_id": other.branch_id},
        ),
        "assign": (
            "POST",
            "/branches/assign-driver",
            {"shipment_id": shipment.shipment_id, "driver_id": driver.user_id},
        ),
        "status": (
            "PATCH",
            f"/branches/shipments/{shipment.shipment_id}/status",
            {"new_status": "IN_TRANSIT"},
        ),
    }
    method, path, body = requests[operation]
    response = client.request(method, path, headers=authorization(manager), json=body)
    assert response.status_code == 403
    assert shipment.current_status == ShipmentStatus.RECEIVED_AT_BRANCH


@pytest.mark.parametrize("target", ["same", "inactive", "missing"])
def test_transfer_rejects_bad_destinations(
    client, db, branch, make_user, make_parcel, authorization, target
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import ShipmentStatus

    shipment = make_parcel(current_status=ShipmentStatus.RECEIVED_AT_BRANCH)
    destination = Branch(
        name="Inactive", location="Dubai", region="Dubai", is_active=False
    )
    db.add(destination)
    db.commit()
    branch_id = {
        "same": branch.branch_id,
        "inactive": destination.branch_id,
        "missing": 999999,
    }[target]
    response = client.post(
        "/branches/transfer",
        headers=authorization(make_user("BRANCH_MANAGER")),
        json={
            "shipment_id": shipment.shipment_id,
            "to_branch_id": branch_id,
        },
    )
    assert response.status_code == (404 if target == "missing" else 409)
    assert shipment.current_branch_id == branch.branch_id


@pytest.mark.parametrize(
    "kind",
    [
        "inactive",
        "wrong_branch",
        "wrong_area",
        "not_driver",
        "missing_region",
        "missing_license",
        "missing",
    ],
)
def test_assignment_rejects_ineligible_driver(
    client, db, make_user, make_parcel, authorization, kind
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import ShipmentStatus

    other = Branch(name="Other", location="Dubai", region="Dubai")
    db.add(other)
    db.commit()
    attributes = {"region": "Dubai", "license_number": "UAE-123"}
    if kind == "inactive":
        attributes["status"] = "INACTIVE"
    if kind == "wrong_branch":
        attributes["branch_id"] = other.branch_id
    if kind == "wrong_area":
        attributes["region"] = "Sharjah"
    if kind == "missing_region":
        attributes["region"] = None
    if kind == "missing_license":
        attributes["license_number"] = None
    candidate = (
        make_user("CUSTOMER")
        if kind == "not_driver"
        else make_user("DRIVER", **attributes)
    )
    shipment = make_parcel(current_status=ShipmentStatus.RECEIVED_AT_BRANCH)
    response = client.post(
        "/branches/assign-driver",
        headers=authorization(make_user("BRANCH_MANAGER")),
        json={
            "shipment_id": shipment.shipment_id,
            "driver_id": 999999 if kind == "missing" else candidate.user_id,
        },
    )
    assert response.status_code in (403, 404, 409, 422), response.text
    assert shipment.assigned_driver_id is None
    assert shipment.current_status == ShipmentStatus.RECEIVED_AT_BRANCH


@pytest.mark.parametrize(
    "new_status", ["DELIVERED", "CREATED", "IN_TRANSIT", "OUT_FOR_DELIVERY", "UNKNOWN"]
)
def test_status_endpoint_rejects_invalid_edges_and_operational_bypasses(
    client,
    make_user,
    make_parcel,
    authorization,
    new_status,
):
    shipment = make_parcel()
    response = client.patch(
        f"/branches/shipments/{shipment.shipment_id}/status",
        headers=authorization(make_user("BRANCH_MANAGER")),
        json={"new_status": new_status},
    )
    assert response.status_code == (422 if new_status == "UNKNOWN" else 409)
    assert shipment.current_status.value == "CREATED"


@pytest.mark.parametrize("operation", ["transfer", "assign", "status"])
def test_operations_roll_back_shipment_and_log_on_audit_failure(
    db,
    branch_service,
    branch,
    make_user,
    make_parcel,
    monkeypatch,
    operation,
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import Shipment, ShipmentStatus, StatusLog

    manager = make_user("BRANCH_MANAGER")
    driver = make_user("DRIVER", region="Dubai", license_number="UAE-123")
    destination = Branch(name="Destination", location="Dubai", region="Dubai")
    db.add(destination)
    db.commit()
    shipment = make_parcel(current_status=ShipmentStatus.RECEIVED_AT_BRANCH)
    identifier, version = shipment.shipment_id, shipment.version_id
    append = branch_service.logs.append

    def append_then_fail(log):
        append(log)
        raise RuntimeError("audit storage unavailable")

    monkeypatch.setattr(branch_service.logs, "append", append_then_fail)
    with pytest.raises(RuntimeError, match="audit storage unavailable"):
        if operation == "transfer":
            branch_service.transfer_shipment(identifier, destination.branch_id, manager)
        elif operation == "assign":
            branch_service.assign_driver(identifier, driver.user_id, manager)
        else:
            branch_service.update_status(
                identifier, ShipmentStatus.IN_TRANSIT, "Private", manager
            )
    restored = db.get(Shipment, identifier)
    assert restored.current_status == ShipmentStatus.RECEIVED_AT_BRANCH
    assert restored.current_branch_id == branch.branch_id
    assert restored.assigned_driver_id is None and restored.version_id == version
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 1


def test_legacy_branch_partial_update_preserves_empty_region(
    client, branch, make_user, authorization
):
    response = client.put(
        f"/branches/{branch.branch_id}",
        headers=authorization(make_user("ADMIN")),
        json={"is_active": False},
    )
    assert response.status_code == 200, response.text
    assert response.json()["region"] == ""
    assert response.json()["is_active"] is False


def test_concurrent_operation_returns_conflict_without_partial_transfer(
    db,
    branch_service,
    branch,
    make_user,
    make_parcel,
    monkeypatch,
):
    from sqlalchemy.orm import Session

    from app.core.errors import ConflictError
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import Shipment, ShipmentStatus, StatusLog

    manager = make_user("BRANCH_MANAGER")
    shipment = make_parcel(current_status=ShipmentStatus.RECEIVED_AT_BRANCH)
    destination = Branch(name="Destination", location="Dubai", region="Dubai")
    db.add(destination)
    db.commit()
    identifier = shipment.shipment_id
    version = shipment.version_id
    update = branch_service.shipments.update

    def race(shipment):
        with Session(db.get_bind()) as other:
            latest = other.get(Shipment, identifier)
            latest.current_status = ShipmentStatus.IN_TRANSIT
            other.commit()
        return update(shipment)

    monkeypatch.setattr(branch_service.shipments, "update", race)
    with pytest.raises(ConflictError, match="Shipment changed"):
        branch_service.transfer_shipment(identifier, destination.branch_id, manager)
    db.expire_all()
    restored = db.get(Shipment, identifier)
    assert restored.current_status == ShipmentStatus.IN_TRANSIT
    assert restored.current_branch_id == branch.branch_id
    assert restored.version_id == version + 1
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 1


@pytest.mark.parametrize("state", ["DELIVERED", "RETURNED", "CANCELLED"])
def test_terminal_shipments_cannot_transfer_or_be_assigned(
    client,
    db,
    make_user,
    make_parcel,
    authorization,
    state,
):
    from app.modules.branches.models import Branch
    from app.modules.shipments.models import ShipmentStatus

    destination = Branch(name="Destination", location="Dubai", region="Dubai")
    db.add(destination)
    db.commit()
    shipment = make_parcel(current_status=ShipmentStatus(state))
    driver = make_user("DRIVER", region="Dubai", license_number="UAE-123")
    headers = authorization(make_user("BRANCH_MANAGER"))
    for path, body in (
        (
            "/branches/transfer",
            {
                "shipment_id": shipment.shipment_id,
                "to_branch_id": destination.branch_id,
            },
        ),
        (
            "/branches/assign-driver",
            {"shipment_id": shipment.shipment_id, "driver_id": driver.user_id},
        ),
    ):
        assert client.post(path, headers=headers, json=body).status_code == 409


def test_delivery_status_cannot_bypass_driver_assignment(
    client, make_user, make_parcel, authorization
):
    from app.modules.shipments.models import ShipmentStatus

    shipment = make_parcel(current_status=ShipmentStatus.RECEIVED_AT_BRANCH)
    response = client.patch(
        f"/branches/shipments/{shipment.shipment_id}/status",
        headers=authorization(make_user("BRANCH_MANAGER")),
        json={"new_status": "OUT_FOR_DELIVERY"},
    )
    assert response.status_code == 409
    assert shipment.current_status == ShipmentStatus.RECEIVED_AT_BRANCH


def test_unallocated_shipments_and_inactive_branches_are_not_operable(
    client,
    db,
    branch,
    make_user,
    make_parcel,
    authorization,
):
    manager = make_user("BRANCH_MANAGER")
    unallocated = make_parcel(current_branch_id=None)
    headers = authorization(manager)
    assert (
        client.patch(
            f"/branches/shipments/{unallocated.shipment_id}/status",
            headers=headers,
            json={"new_status": "PICKED_UP"},
        ).status_code
        == 403
    )
    branch.is_active = False
    db.commit()
    assert (
        client.get(f"/branches/{branch.branch_id}/parcels", headers=headers).status_code
        == 409
    )


def test_status_update_note_limit_and_missing_shipments(
    client, make_user, make_parcel, authorization
):
    shipment = make_parcel()
    headers = authorization(make_user("BRANCH_MANAGER"))
    assert (
        client.patch(
            f"/branches/shipments/{shipment.shipment_id}/status",
            headers=headers,
            json={"new_status": "PICKED_UP", "note": "x" * 1001},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/branches/shipments/999999/status",
            headers=headers,
            json={"new_status": "PICKED_UP"},
        ).status_code
        == 404
    )
