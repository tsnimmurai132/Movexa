"""Frontend field compatibility, customer isolation, and browser CORS contract."""

import pytest


@pytest.fixture
def frontend_shipment_data():
    return {
        "sender_name": "Sender Customer",
        "receiver_name": "Receiver Customer",
        "sender_phone": "+971 501234567",
        "receiver_phone": "+971 509876543",
        "origin_address": "Marina Building 1, Dubai",
        "dest_address": "Business Bay Building 2, Dubai",
        "origin_region": "Dubai",
        "destination_region": "Dubai",
        "weight": "2.000",
        "shipment_type": "STANDARD",
    }


def test_frontend_fields_create_and_list_owned_shipments(
    client, make_user, authorization, frontend_shipment_data
):
    headers = authorization(make_user())
    other_headers = authorization(make_user())
    created = client.post(
        "/api/shipments", headers=headers, json=frontend_shipment_data
    )
    assert created.status_code == 201, created.text
    shipment = created.json()
    assert shipment["tracking_id"]
    assert shipment["cost"] == "30.00"
    assert shipment["pickup_address"] == frontend_shipment_data["origin_address"]
    assert shipment["delivery_address"] == frontend_shipment_data["dest_address"]
    assert shipment["weight_kg"] == "2.000"
    assert shipment["current_status"] == "CREATED"
    listed = client.get("/api/shipments/my-shipments", headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json() == [shipment]
    assert client.get("/api/shipments", headers=headers).json() == [shipment]
    assert client.get(
        "/api/shipments/my-shipments", headers=other_headers
    ).json() == []
    assert client.get(
        "/api/shipments/my-shipments", headers=headers, params={"offset": 1}
    ).json() == []
    # The static list path must not interfere with shipment detail lookup.
    assert client.get(
        f"/api/shipments/{shipment['shipment_id']}", headers=headers
    ).json() == shipment


@pytest.mark.parametrize("weight", ["0", "-1", "1000.001", "1.0001", "NaN"])
def test_frontend_weight_alias_keeps_validation(
    client, make_user, authorization, frontend_shipment_data, weight
):
    response = client.post(
        "/api/shipments",
        headers=authorization(make_user()),
        json={**frontend_shipment_data, "weight": weight},
    )
    assert response.status_code == 422


def test_my_shipments_alias_still_requires_customer_auth(
    client, make_user, authorization
):
    assert client.get("/api/shipments/my-shipments").status_code == 401
    response = client.get(
        "/api/shipments/my-shipments", headers=authorization(make_user("ADMIN"))
    )
    assert response.status_code == 403


@pytest.mark.parametrize(
    "origin", ["http://localhost:5173", "http://127.0.0.1:5173"]
)
def test_frontend_cors_preflight_allows_bearer_json_posts(client, origin):
    response = client.options(
        "/api/shipments",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]
    headers = response.headers["access-control-allow-headers"].lower()
    assert "authorization" in headers and "content-type" in headers
    actual = client.get("/api/shipments/my-shipments", headers={"Origin": origin})
    assert actual.status_code == 401
    assert actual.headers["access-control-allow-origin"] == origin
