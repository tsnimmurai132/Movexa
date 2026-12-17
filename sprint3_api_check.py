"""Run the requested Sprint 3 checks against the existing HTTP backend.

This creates records and mutates shipment 1. Set MOVEXA_TEST_PASSWORD before
running. Passwords and bearer tokens are excluded from the saved results.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import httpx


BASE_URL = "http://127.0.0.1:8000"
PASSWORD = os.environ["MOVEXA_TEST_PASSWORD"]
REPORT = Path(__file__).with_name("sprint3_api_results.json")
results = {"base_url": BASE_URL, "started_at": datetime.now(UTC).isoformat(), "steps": []}
shipment_fields = (
    "shipment_id", "tracking_id", "current_status", "current_branch_id",
    "assigned_driver_id", "origin_region", "destination_region", "version_id",
)


def redact(value):
    if isinstance(value, dict):
        return {key: "[REDACTED]" if key in {"password", "access_token", "refresh_token"}
                else redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return value.replace(PASSWORD, "[REDACTED]")
    return value


def save():
    REPORT.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def request(client, label, method, path, token=None, payload=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = client.request(method, path, headers=headers, json=payload)
    try:
        body = response.json()
    except ValueError:
        body = {"detail": response.text[:500]}
    record = {"label": label, "method": method, "path": path,
              "status_code": response.status_code, "response": redact(body)}
    if payload is not None:
        record["request"] = redact(payload)
    results["steps"].append(record)
    save()
    if isinstance(body, list):
        display = [{key: item.get(key) for key in shipment_fields} for item in body
                   if item.get("shipment_id") == 1]
    elif "access_token" in body:
        display = {"role": body.get("role")}
    elif "shipment_id" in body:
        display = {key: body.get(key) for key in shipment_fields}
    else:
        display = redact(body)
    print(json.dumps({"step": label, "status": response.status_code, "result": display}), flush=True)
    return response, body


def login(client, label, email):
    response, body = request(client, label, "POST", "/api/auth/login",
                             payload={"email": email, "password": PASSWORD})
    return body["access_token"] if response.is_success else None


def snapshot(client, label, token, branch_id):
    response, body = request(client, label, "GET", f"/branches/{branch_id}/parcels", token)
    if response.is_success:
        return next((item for item in body if item["shipment_id"] == 1), None)
    return None


def main():
    with httpx.Client(base_url=BASE_URL, timeout=20) as client:
        admin = login(client, "Admin login", "admin2@movexa.com")
        if admin is None:
            admin = login(client, "Super Admin fallback login", "superadmin@movexa.com")
        if admin is None:
            raise RuntimeError("Neither supplied administrator could sign in")

        response, branch = request(client, "1. Create requested branch", "POST", "/api/branches", admin, {
            "name": "Abu Dhabi Branch", "location": "Abu Dhabi", "region": "UAE",
        })
        if not response.is_success:
            raise RuntimeError("Branch creation failed; no new branch ID is available")
        branch_id = branch["branch_id"]
        results["new_branch_id"] = branch_id

        driver_payload = {
            "full_name": "Driver 1", "email": "driver1@movexa.com", "phone": "+971501234571",
            "password": PASSWORD, "region": "Syria", "branch_id": 1, "role": "DRIVER",
            "department": "Operations", "license_number": "DRV-12345",
        }
        response, driver = request(client, "2. Create driver with exact requested payload", "POST",
                                   "/api/admin/staff", admin, driver_payload)
        if response.status_code == 422:
            corrected = {key: value for key, value in driver_payload.items() if key != "department"}
            response, driver = request(client, "2b. Retry driver creation omitting unsupported department", "POST",
                                       "/api/admin/staff", admin, corrected)
        if not response.is_success:
            raise RuntimeError("Driver creation failed; no driver ID is available")
        driver_id = driver["user_id"]
        results["new_driver_user_id"] = driver_id

        manager = login(client, "3. Source Branch Manager login", "manager1@movexa.com")
        if manager is None:
            raise RuntimeError("Source manager sign-in failed")
        _, profile = request(client, "Source manager profile", "GET", "/api/users/me", manager)
        source_id = profile["branch_id"]
        initial = snapshot(client, "Initial shipment state", manager, source_id)
        if initial:
            results["initial_shipment"] = {key: initial.get(key) for key in shipment_fields}
        request(client, "3. Assign requested driver to shipment 1", "POST", "/branches/assign-driver", manager,
                {"shipment_id": 1, "driver_id": driver_id})
        snapshot(client, "Verify shipment after driver assignment attempt", manager, source_id)

        transfer_response, transfer = request(client, "4. Transfer shipment 1 to new branch", "POST",
                                              "/branches/transfer", manager,
                                              {"shipment_id": 1, "to_branch_id": branch_id})
        snapshot(client, "Verify original branch parcel list after transfer", manager, source_id)

        destination_email = f"abudhabi.manager.{branch_id}@movexa.com"
        response, destination_manager = request(client, "5. Create manager for new branch", "POST", "/api/admin/staff", admin, {
            "full_name": "Abu Dhabi Branch Manager", "email": destination_email,
            "phone": "+971501234572", "password": PASSWORD, "region": "UAE",
            "branch_id": branch_id, "role": "BRANCH_MANAGER", "department": "Operations",
        })
        if not response.is_success:
            raise RuntimeError("Destination manager creation failed")
        results["destination_manager_user_id"] = destination_manager["user_id"]
        results["destination_manager_email"] = destination_email
        destination_token = login(client, "5. Destination Branch Manager login", destination_email)
        if destination_token is None:
            raise RuntimeError("Destination manager sign-in failed")
        snapshot(client, "Verify destination branch parcel list", destination_token, branch_id)
        for status in ("IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED"):
            request(client, f"5. Requested status update to {status}", "PATCH", "/branches/shipments/1/status",
                    destination_token, {"new_status": status})
            snapshot(client, f"Verify state after {status} attempt", destination_token, branch_id)

        # Independently demonstrate source branch scope after a successful transfer.
        if transfer_response.is_success:
            request(client, "Verify former manager cannot mutate transferred shipment", "PATCH",
                    "/branches/shipments/1/status", manager, {"new_status": "RECEIVED_AT_BRANCH"})
        final = snapshot(client, "Final shipment state", destination_token if transfer_response.is_success else manager,
                         branch_id if transfer_response.is_success else source_id)
        if final:
            results["final_shipment"] = {key: final.get(key) for key in shipment_fields}
        tracking_id = (final or initial or transfer).get("tracking_id")
        if tracking_id:
            request(client, "Verify public tracking without Authorization", "GET", f"/tracking/{tracking_id}")
        results["completed_at"] = datetime.now(UTC).isoformat()
        save()
        print(f"Saved results: {REPORT.name}", flush=True)


if __name__ == "__main__":
    main()
