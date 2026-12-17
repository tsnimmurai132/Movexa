"""The unauthenticated projection must never expose private shipment data."""

from datetime import UTC, datetime, timedelta

import pytest


@pytest.mark.parametrize("prefix", ["", "/api"])
def test_tracking_is_public_and_unknown_ids_are_404(client, prefix):
    response = client.get(f"{prefix}/tracking/MVX-UNKNOWN")
    assert response.status_code == 404
    assert response.json() == {"detail": "Shipment not found"}


@pytest.mark.parametrize("prefix", ["", "/api"])
def test_tracking_projects_only_safe_fields(client, make_parcel, prefix):
    shipment = make_parcel()
    response = client.get(f"{prefix}/tracking/{shipment.tracking_id}")
    assert response.status_code == 200, response.text
    public = response.json()
    assert set(public) == {"tracking_id", "current_status", "history"}
    assert public["tracking_id"] == shipment.tracking_id
    assert public["current_status"] == "CREATED"
    assert len(public["history"]) == 1
    item = public["history"][0]
    assert set(item) == {"old_status", "new_status", "timestamp", "note"}
    assert item["old_status"] is None and item["new_status"] == "CREATED"
    assert item["timestamp"].endswith("Z")
    for private in (
        shipment.sender_name,
        shipment.sender_phone,
        shipment.receiver_name,
        shipment.receiver_phone,
        shipment.pickup_address,
        shipment.delivery_address,
        "Private instructions",
        "changed_by",
        "customer_id",
        "branch_id",
        "driver_id",
        "payment_state",
        "cost",
        "password_hash",
    ):
        assert private not in response.text


def test_tracking_orders_history_by_timestamp_then_log_id(client, db, make_parcel):
    from app.modules.shipments.models import ShipmentEvent, ShipmentStatus, StatusLog

    shipment = make_parcel()
    initial = shipment.status_logs[0]
    timestamp = datetime(2026, 1, 1, tzinfo=UTC)
    initial.changed_at = timestamp
    # Insert out of chronological order, including equal timestamps.
    for old, new, at in (
        ("PICKED_UP", "RECEIVED_AT_BRANCH", timestamp + timedelta(hours=2)),
        ("CREATED", "PICKED_UP", timestamp + timedelta(hours=1)),
        ("RECEIVED_AT_BRANCH", "OUT_FOR_DELIVERY", timestamp + timedelta(hours=2)),
    ):
        db.add(
            StatusLog(
                shipment=shipment,
                old_status=ShipmentStatus(old),
                new_status=ShipmentStatus(new),
                changed_at=at,
                changed_by=shipment.customer_id,
                event=ShipmentEvent.STATUS_CHANGED,
                note="Private Receiver at apartment 456",
            )
        )
    shipment.current_status = ShipmentStatus.OUT_FOR_DELIVERY
    db.commit()
    public = client.get(f"/tracking/{shipment.tracking_id}").json()
    assert public["current_status"] == "OUT_FOR_DELIVERY"
    assert [item["new_status"] for item in public["history"]] == [
        "CREATED",
        "PICKED_UP",
        "RECEIVED_AT_BRANCH",
        "OUT_FOR_DELIVERY",
    ]
    assert public["history"][-1]["old_status"] == "RECEIVED_AT_BRANCH"
    assert "Private" not in str(public)


def test_tracking_does_not_expose_edit_notes(client, db, make_parcel):
    from app.modules.shipments.models import ShipmentEvent, ShipmentStatus, StatusLog

    shipment = make_parcel()
    db.add(
        StatusLog(
            shipment=shipment,
            old_status=ShipmentStatus.CREATED,
            new_status=ShipmentStatus.CREATED,
            changed_by=shipment.customer_id,
            event=ShipmentEvent.EDITED,
            note="Safe looking prefix; private@example.com",
        )
    )
    db.commit()
    response = client.get(f"/tracking/{shipment.tracking_id}")
    assert response.json()["history"][-1]["note"] is None
    assert "private@example.com" not in response.text


def test_tracking_rejects_oversized_tracking_ids(client):
    assert client.get("/tracking/" + "x" * 41).status_code == 422
