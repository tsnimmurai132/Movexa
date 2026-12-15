"""Customer shipment and mock-payment HTTP integration contracts."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select


@pytest.fixture
def shipment_data():
    return {
        "sender_name": "Sender Customer",
        "sender_phone": "+971 501234567",
        "receiver_name": "Receiver Customer",
        "receiver_phone": "+971 509876543",
        "pickup_address": "Marina Building 1, Dubai",
        "delivery_address": "Business Bay Building 2, Dubai",
        "origin_region": "Dubai",
        "destination_region": "Dubai",
        "weight_kg": "2.000",
        "shipment_type": "STANDARD",
    }


def create_shipment(client, headers, data):
    response = client.post("/api/shipments", headers=headers, json=data)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_returns_server_price_tracking_and_initial_history(
    client, db, make_user, authorization, shipment_data
):
    from app.modules.shipments.models import Shipment, StatusLog

    customer = make_user()
    headers = authorization(customer)
    first = create_shipment(client, headers, shipment_data)
    second = create_shipment(client, headers, shipment_data)
    assert first["tracking_id"] and first["tracking_id"] != second["tracking_id"]
    assert first["customer_id"] == customer.user_id
    assert first["current_status"] == "CREATED"
    assert first["payment_state"] == "UNPAID"
    assert Decimal(first["cost"]) == Decimal("30.00")
    assert first["currency"] == "AED"
    assert first["created_at"] and first["updated_at"]
    assert len(first["status_logs"]) == 1
    log = first["status_logs"][0]
    assert log["old_status"] is None and log["new_status"] == "CREATED"
    assert log["event"] == "CREATED" and log["changed_by"] == customer.user_id
    assert log["shipment_id"] == first["shipment_id"] and log["changed_at"]
    assert db.scalar(select(func.count()).select_from(Shipment)) == 2
    assert db.scalar(select(func.count()).select_from(StatusLog)) == 2


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, "30.00"),
        ({"destination_region": "Abu Dhabi"}, "45.00"),
        ({"shipment_type": "EXPRESS"}, "45.00"),
        ({"weight_kg": "0.001"}, "20.01"),
    ],
)
def test_authenticated_estimate_matches_creation_price(
    client, make_user, authorization, shipment_data, changes, expected
):
    headers = authorization(make_user())
    data = {**shipment_data, **changes}
    estimate = client.post(
        "/api/shipments/estimate",
        headers=headers,
        json={
            key: data[key]
            for key in (
                "origin_region",
                "destination_region",
                "weight_kg",
                "shipment_type",
            )
        },
    )
    assert estimate.status_code == 200, estimate.text
    assert Decimal(estimate.json()["amount"]) == Decimal(expected)
    assert estimate.json()["currency"] == "AED"
    shipment = create_shipment(client, headers, data)
    assert Decimal(shipment["cost"]) == Decimal(expected)


@pytest.mark.parametrize(
    "injection",
    [
        {"cost": "0.01"},
        {"customer_id": 99999},
        {"tracking_id": "FORGED"},
        {"current_status": "DELIVERED"},
        {"payment_state": "PAID"},
        {"currency": "USD"},
    ],
)
def test_customer_cannot_supply_server_owned_fields(
    client, make_user, authorization, shipment_data, injection
):
    headers = authorization(make_user())
    response = client.post(
        "/api/shipments", headers=headers, json={**shipment_data, **injection}
    )
    assert response.status_code == 422
    shipment = create_shipment(client, headers, shipment_data)
    response = client.patch(
        f"/api/shipments/{shipment['shipment_id']}", headers=headers, json=injection
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "changes",
    [
        {"sender_name": " "},
        {"sender_phone": "invalid"},
        {"receiver_phone": "invalid"},
        {"pickup_address": " "},
        {"delivery_address": " "},
        {"origin_region": " "},
        {"destination_region": " "},
        {"weight_kg": "0"},
        {"weight_kg": "-1"},
        {"weight_kg": "1000.001"},
        {"weight_kg": "1.0001"},
        {"weight_kg": "NaN"},
        {"shipment_type": "UNSUPPORTED"},
    ],
)
def test_invalid_shipments_are_rejected(
    client, make_user, authorization, shipment_data, changes
):
    response = client.post(
        "/api/shipments",
        headers=authorization(make_user()),
        json={**shipment_data, **changes},
    )
    assert response.status_code == 422


def test_list_and_get_restrict_results_to_current_customer(
    client, make_user, authorization, shipment_data
):
    owner, other = make_user(), make_user()
    owner_headers, other_headers = authorization(owner), authorization(other)
    first = create_shipment(client, owner_headers, shipment_data)
    second = create_shipment(client, owner_headers, shipment_data)
    create_shipment(client, other_headers, shipment_data)
    listed = client.get("/api/shipments", headers=owner_headers)
    assert listed.status_code == 200
    assert {item["shipment_id"] for item in listed.json()} == {
        first["shipment_id"],
        second["shipment_id"],
    }
    page = client.get(
        "/api/shipments", headers=owner_headers, params={"offset": 1, "limit": 1}
    )
    assert page.status_code == 200 and len(page.json()) == 1
    assert page.json()[0] in listed.json()
    detail = client.get(f"/api/shipments/{first['shipment_id']}", headers=owner_headers)
    assert detail.status_code == 200 and detail.json() == first


@pytest.mark.parametrize("target", ["other", "missing"])
@pytest.mark.parametrize("operation", ["get", "edit", "cancel", "pay"])
def test_other_customer_and_missing_shipments_are_hidden(
    client, make_user, authorization, shipment_data, target, operation
):
    owner_headers = authorization(make_user())
    other_headers = authorization(make_user())
    shipment = create_shipment(client, owner_headers, shipment_data)
    identifier = shipment["shipment_id"] if target == "other" else 999999
    path = f"/api/shipments/{identifier}"
    if operation == "get":
        response = client.get(path, headers=other_headers)
    elif operation == "edit":
        response = client.patch(path, headers=other_headers, json={"weight_kg": "3"})
    elif operation == "cancel":
        response = client.post(f"{path}/cancel", headers=other_headers)
    else:
        response = client.post(
            f"{path}/pay", headers=other_headers, json={"success": True}
        )
    assert response.status_code == 404
    unchanged = client.get(
        f"/api/shipments/{shipment['shipment_id']}", headers=owner_headers
    ).json()
    assert unchanged == shipment


def test_edit_recalculates_tariff_and_appends_audit_event(
    client, make_user, authorization, shipment_data
):
    headers = authorization(make_user())
    shipment = create_shipment(client, headers, shipment_data)
    path = f"/api/shipments/{shipment['shipment_id']}"
    edited = client.patch(
        path,
        headers=headers,
        json={
            "destination_region": "Abu Dhabi",
            "weight_kg": "3",
            "shipment_type": "EXPRESS",
            "receiver_name": "Updated Receiver",
        },
    )
    assert edited.status_code == 200, edited.text
    result = edited.json()
    assert Decimal(result["cost"]) == Decimal("75.00")
    assert result["receiver_name"] == "Updated Receiver"
    assert result["tracking_id"] == shipment["tracking_id"]
    assert result["current_status"] == "CREATED"
    assert result["updated_at"] >= shipment["updated_at"]
    assert [log["event"] for log in result["status_logs"]] == ["CREATED", "EDITED"]
    assert result["status_logs"][-1]["old_status"] == "CREATED"
    assert result["status_logs"][-1]["new_status"] == "CREATED"
    assert client.get(path, headers=headers).json() == result
    contact_edit = client.patch(
        path, headers=headers, json={"delivery_address": "Updated street address"}
    )
    assert contact_edit.status_code == 200
    assert Decimal(contact_edit.json()["cost"]) == Decimal("75.00")


@pytest.mark.parametrize("changes", [{}, {"weight_kg": None}, {"receiver_name": None}])
def test_empty_or_null_edit_is_rejected(
    client, make_user, authorization, shipment_data, changes
):
    headers = authorization(make_user())
    shipment = create_shipment(client, headers, shipment_data)
    response = client.patch(
        f"/api/shipments/{shipment['shipment_id']}", headers=headers, json=changes
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "status", ["PICKED_UP", "IN_TRANSIT", "DELIVERED", "CANCELLED"]
)
@pytest.mark.parametrize("operation", ["edit", "cancel", "pay"])
def test_orders_after_created_reject_customer_mutations(
    client, db, make_user, authorization, shipment_data, status, operation
):
    from app.modules.shipments.models import Shipment, ShipmentStatus

    headers = authorization(make_user())
    shipment = create_shipment(client, headers, shipment_data)
    identifier = shipment["shipment_id"]
    model = db.get(Shipment, identifier)
    model.current_status = ShipmentStatus(status)
    db.commit()
    path = f"/api/shipments/{identifier}"
    if operation == "edit":
        response = client.patch(path, headers=headers, json={"weight_kg": "3"})
    else:
        response = client.post(
            f"{path}/{operation}",
            headers=headers,
            **({"json": {"success": True}} if operation == "pay" else {}),
        )
    assert response.status_code == 409
    db.refresh(model)
    assert model.current_status == ShipmentStatus(status)
    assert Decimal(model.cost) == Decimal("30.00")
    assert len(model.status_logs) == 1


def test_cancel_is_logged_and_not_repeatable(
    client, make_user, authorization, shipment_data
):
    headers = authorization(make_user())
    shipment = create_shipment(client, headers, shipment_data)
    path = f"/api/shipments/{shipment['shipment_id']}"
    response = client.post(f"{path}/cancel", headers=headers)
    assert response.status_code == 200, response.text
    cancelled = response.json()
    assert cancelled["current_status"] == "CANCELLED"
    assert cancelled["payment_state"] == "UNPAID"
    assert [log["event"] for log in cancelled["status_logs"]] == [
        "CREATED",
        "CANCELLED",
    ]
    assert cancelled["status_logs"][-1]["old_status"] == "CREATED"
    assert cancelled["status_logs"][-1]["new_status"] == "CANCELLED"
    assert client.post(f"{path}/cancel", headers=headers).status_code == 409


def test_failed_payment_can_retry_success_and_paid_order_cannot_be_repriced(
    client, db, make_user, authorization, shipment_data
):
    from app.modules.payments.models import PaymentStatus, PaymentTransaction

    headers = authorization(make_user())
    shipment = create_shipment(client, headers, shipment_data)
    path = f"/api/shipments/{shipment['shipment_id']}"
    failed = client.post(f"{path}/pay", headers=headers, json={"success": False})
    assert failed.status_code in (200, 201), failed.text
    assert failed.json()["status"] == "FAILED"
    after_failure = client.get(path, headers=headers).json()
    assert after_failure["payment_state"] == "UNPAID"
    assert after_failure["current_status"] == "CREATED"
    paid = client.post(f"{path}/pay", headers=headers, json={"success": True})
    assert paid.status_code in (200, 201), paid.text
    assert paid.json()["status"] == "SUCCESS"
    assert Decimal(paid.json()["amount"]) == Decimal(shipment["cost"])
    assert paid.json()["currency"] == "AED"
    assert paid.json()["reference"] != failed.json()["reference"]
    assert paid.json()["created_at"]
    after_payment = client.get(path, headers=headers).json()
    assert after_payment["payment_state"] == "PAID"
    assert after_payment["current_status"] == "CREATED"
    assert len(after_payment["status_logs"]) == 1
    for success in (True, False):
        assert (
            client.post(
                f"{path}/pay", headers=headers, json={"success": success}
            ).status_code
            == 409
        )
    assert (
        client.patch(path, headers=headers, json={"weight_kg": "4"}).status_code == 409
    )
    attempts = list(
        db.scalars(select(PaymentTransaction).order_by(PaymentTransaction.payment_id))
    )
    assert [attempt.status for attempt in attempts] == [
        PaymentStatus.FAILED,
        PaymentStatus.SUCCESS,
    ]
    cancelled = client.post(f"{path}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["current_status"] == "CANCELLED"
    assert cancelled.json()["payment_state"] == "PAID"
    assert db.scalar(select(func.count()).select_from(PaymentTransaction)) == 2


@pytest.mark.parametrize("role", ["SUPER_ADMIN", "ADMIN", "BRANCH_MANAGER", "DRIVER"])
def test_only_customers_can_use_shipment_and_payment_endpoints(
    client, make_user, authorization, shipment_data, role
):
    headers = authorization(make_user(role))
    calls = [
        (
            "POST",
            "/api/shipments/estimate",
            {
                key: shipment_data[key]
                for key in (
                    "origin_region",
                    "destination_region",
                    "weight_kg",
                    "shipment_type",
                )
            },
        ),
        ("POST", "/api/shipments", shipment_data),
        ("GET", "/api/shipments", None),
        ("GET", "/api/shipments/999999", None),
        ("PATCH", "/api/shipments/999999", {"weight_kg": "3"}),
        ("POST", "/api/shipments/999999/cancel", None),
        ("POST", "/api/shipments/999999/pay", {"success": True}),
    ]
    for method, path, body in calls:
        response = client.request(
            method, path, headers=headers, **({"json": body} if body else {})
        )
        assert response.status_code == 403, (method, path, response.text)


def test_missing_credentials_are_rejected_for_shipment_and_payment_endpoints(
    client, shipment_data
):
    calls = [
        ("POST", "/api/shipments", shipment_data),
        (
            "POST",
            "/api/shipments/estimate",
            {
                key: shipment_data[key]
                for key in (
                    "origin_region",
                    "destination_region",
                    "weight_kg",
                    "shipment_type",
                )
            },
        ),
        ("GET", "/api/shipments", None),
        ("GET", "/api/shipments/1", None),
        ("PATCH", "/api/shipments/1", {"weight_kg": "3"}),
        ("POST", "/api/shipments/1/cancel", None),
        ("POST", "/api/shipments/1/pay", {"success": True}),
    ]
    for method, path, body in calls:
        response = client.request(method, path, **({"json": body} if body else {}))
        assert response.status_code == 401, (method, path, response.text)
