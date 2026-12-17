"""Complete shipment 1 through the running API and save credential-free evidence."""

import json
import os
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import httpx


BASE_URL = "http://127.0.0.1:8000"
PASSWORD = os.environ["MOVEXA_TEST_PASSWORD"]
TRACKING_ID = "MVX-9354DED1877A94F4198ADD59AC746180"
REPORT = Path(__file__).with_name("sprint3_lifecycle_results.json")
FIELDS = (
    "shipment_id", "tracking_id", "current_status", "current_branch_id",
    "assigned_driver_id", "origin_region", "destination_region", "version_id",
)
results = {"base_url": BASE_URL, "started_at": datetime.now(UTC).isoformat(), "steps": []}


def safe(value):
    if isinstance(value, dict):
        return {key: "[REDACTED]" if key in {"password", "access_token", "refresh_token"}
                else safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [safe(item) for item in value]
    if isinstance(value, str):
        return value.replace(PASSWORD, "[REDACTED]")
    return value


def save():
    REPORT.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def summary(body):
    if isinstance(body, list):
        return [summary(item) for item in body]
    if isinstance(body, dict) and "shipment_id" in body:
        return {key: body.get(key) for key in FIELDS}
    if isinstance(body, dict) and "access_token" in body:
        return {"role": body.get("role"), "token_type": body.get("token_type")}
    return safe(body)


def call(client, label, method, path, token=None, payload=None):
    response = client.request(method, path, json=payload,
                              headers={"Authorization": f"Bearer {token}"} if token else {})
    body = response.json()
    record = {"label": label, "method": method, "path": path,
              "status_code": response.status_code,
              "authorization_sent": "authorization" in response.request.headers,
              "response": summary(body)}
    if payload is not None:
        record["request"] = safe(payload)
    results["steps"].append(record)
    save()
    print(json.dumps({"step": label, "status": response.status_code, "result": summary(body)}), flush=True)
    response.raise_for_status()
    return body


def login(client, email):
    return call(client, f"Login {email}", "POST", "/api/auth/login",
                payload={"email": email, "password": PASSWORD})["access_token"]


def shipment(client, token):
    for offset in range(0, 100000, 100):
        parcels = call(client, "Read branch 2 parcel state", "GET",
                       f"/branches/2/parcels?offset={offset}&limit=100", token)
        match = next((parcel for parcel in parcels if parcel["shipment_id"] == 1), None)
        if match:
            return {key: match.get(key) for key in FIELDS}
        if len(parcels) < 100:
            break
    raise RuntimeError("Shipment 1 was not found at branch 2")


def main():
    with httpx.Client(base_url=BASE_URL, timeout=20) as client:
        manager = login(client, "abudhabi.manager.2@movexa.com")
        profile = call(client, "Verify branch 2 manager profile", "GET", "/api/users/me", manager)
        assert profile["role"] == "BRANCH_MANAGER" and profile["branch_id"] == 2
        assert profile["region"].strip().casefold() == "uae"
        results["manager_user_id"] = profile["user_id"]
        initial = shipment(client, manager)
        assert initial["current_status"] == "IN_TRANSIT" and initial["assigned_driver_id"] is None
        assert initial["tracking_id"] == TRACKING_ID
        results["initial_shipment"] = initial
        before_tracking = call(client, "Read initial public history", "GET", f"/tracking/{TRACKING_ID}")

        received = call(client, "1. Mark shipment RECEIVED_AT_BRANCH", "PATCH", "/branches/shipments/1/status", manager,
                        {"new_status": "RECEIVED_AT_BRANCH", "note": "Arrived at Abu Dhabi branch"})
        assert received["current_status"] == "RECEIVED_AT_BRANCH" and received["current_branch_id"] == 2

        admin = login(client, "admin2@movexa.com")
        drivers = call(client, "2. Find existing eligible branch 2 UAE driver", "GET", "/api/admin/staff?role=DRIVER", admin)
        driver = next((user for user in drivers if user["branch_id"] == 2
                       and (user.get("region") or "").strip().casefold() == "uae"
                       and user["status"] == "ACTIVE" and user.get("license_number") == "DRV-UAE-001"), None)
        results["driver_created"] = driver is None
        if driver is None:
            driver = call(client, "2. Create licensed branch 2 UAE driver", "POST", "/api/admin/staff", admin, {
                "full_name": "UAE Driver 1", "email": "driver.uae.2@movexa.com",
                "phone": "+971501234573", "password": PASSWORD, "role": "DRIVER",
                "branch_id": 2, "region": "UAE", "license_number": "DRV-UAE-001",
            })
        driver_id = driver["user_id"]
        results["driver_user_id"] = driver_id
        results["driver_email"] = driver["email"]

        assigned = call(client, "2. Assign UAE driver; verify automatic OUT_FOR_DELIVERY", "POST",
                        "/branches/assign-driver", manager, {"shipment_id": 1, "driver_id": driver_id})
        assert assigned["current_status"] == "OUT_FOR_DELIVERY"
        assert assigned["assigned_driver_id"] == driver_id and assigned["current_branch_id"] == 2
        assignment_state = shipment(client, manager)
        assert assignment_state["current_status"] == "OUT_FOR_DELIVERY"
        assert assignment_state["assigned_driver_id"] == driver_id

        delivered = call(client, "3. Mark shipment DELIVERED", "PATCH", "/branches/shipments/1/status", manager,
                         {"new_status": "DELIVERED", "note": "Delivered to receiver"})
        assert delivered["current_status"] == "DELIVERED"
        final = shipment(client, manager)
        assert final["current_status"] == "DELIVERED" and final["current_branch_id"] == 2
        assert final["assigned_driver_id"] == driver_id
        assert final["version_id"] == initial["version_id"] + 3
        results["final_shipment"] = final

        tracking = call(client, "3. Verify final public tracking without Authorization", "GET", f"/tracking/{TRACKING_ID}")
        assert tracking["tracking_id"] == TRACKING_ID and tracking["current_status"] == "DELIVERED"
        assert len(tracking["history"]) == len(before_tracking["history"]) + 3
        assert tracking["history"][:-3] == before_tracking["history"]
        assert [item["new_status"] for item in tracking["history"][-3:]] == [
            "RECEIVED_AT_BRANCH", "OUT_FOR_DELIVERY", "DELIVERED",
        ]
        assert [item["old_status"] for item in tracking["history"][-3:]] == [
            "IN_TRANSIT", "RECEIVED_AT_BRANCH", "OUT_FOR_DELIVERY",
        ]
        results["public_tracking"] = tracking
        results["completed_at"] = datetime.now(UTC).isoformat()
        save()
        print("FINAL", json.dumps(final), flush=True)
        for item in tracking["history"]:
            moment = datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))
            local = moment.astimezone(timezone(timedelta(hours=4)))
            print("HISTORY", local.strftime("%Y-%m-%d %H:%M:%S +04"), item["old_status"], "->", item["new_status"], repr(item["note"]), flush=True)
        print("All lifecycle verifications passed. Saved", REPORT.name, flush=True)


if __name__ == "__main__":
    main()
