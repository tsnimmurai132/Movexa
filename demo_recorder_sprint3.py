r"""Record Sprint 3 against the running Movexa frontend and FastAPI backend.

Run from backend:
    .\venv\Scripts\python.exe demo_recorder_sprint3.py

The recorded browser is headed, with a 1280x720 viewport and video. Real API
setup creates one demo customer and two parcels in the manager's branch. One
parcel demonstrates receipt and driver assignment; the other demonstrates
transfer, since OUT_FOR_DELIVERY cannot transition back to IN_TRANSIT. The
specified original tracking ID is shown without changing its shipment.

All recorded actions use the real UI; no responses or page content are mocked.
Pauses of 2-3 seconds provide viewing time alongside explicit readiness checks.
Videos, screenshots, and credential-redacted JSON evidence go to recordings/.
On failure the context still closes and saves a .failed.webm and error screenshot.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect, sync_playwright

VIEWPORT = {"width": 1280, "height": 720}
DEFAULT_TRACKING_ID = "MVX-9354DED1877A94F4198ADD59AC746180"
SHIPMENT_FIELDS = (
    "shipment_id",
    "tracking_id",
    "current_status",
    "current_branch_id",
    "assigned_driver_id",
    "origin_region",
    "destination_region",
    "version_id",
)


class DemoError(RuntimeError):
    """An actionable setup, API, or UI failure."""


def redact(value: Any, hidden: set[str]) -> Any:
    if isinstance(value, str):
        value = re.sub(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+\b", "[REDACTED]", value)
        for secret in sorted(hidden, key=len, reverse=True):
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return value
    if isinstance(value, list):
        return [redact(item, hidden) for item in value]
    if isinstance(value, dict):
        sensitive = {
            "password",
            "authorization",
            "access_token",
            "refresh_token",
            "token",
        }
        return {
            key: "[REDACTED]" if str(key).lower() in sensitive else redact(item, hidden)
            for key, item in value.items()
        }
    return value


def projection(value: Any) -> Any:
    if isinstance(value, dict) and "shipment_id" in value:
        return {key: value.get(key) for key in SHIPMENT_FIELDS if key in value}
    if isinstance(value, list):
        return [projection(item) for item in value]
    return value


def checked(condition: bool, message: str) -> None:
    if not condition:
        raise DemoError(message)


class Backend:
    def __init__(self, client: httpx.Client, report: dict, hidden: set[str]):
        self.client, self.report, self.hidden = client, report, hidden

    def call(
        self, method: str, path: str, token: str = "", payload: dict | None = None
    ) -> Any:
        response = self.client.request(
            method,
            path,
            json=payload,
            headers={"Authorization": f"Bearer {token}"} if token else {},
        )
        try:
            data = response.json()
        except ValueError:
            raise DemoError(
                f"{method} {path} returned non-JSON HTTP {response.status_code}."
            ) from None
        if isinstance(data, dict) and data.get("access_token"):
            self.hidden.add(data["access_token"])
        self.report["api_setup_and_verification"].append(
            redact(
                {
                    "method": method,
                    "path": path,
                    "status": response.status_code,
                    "request": payload,
                    "response": projection(data),
                },
                self.hidden,
            )
        )
        if not response.is_success:
            raise DemoError(
                f"{method} {path} failed ({response.status_code}): {data.get('detail', data)}"
            )
        return data

    def login(self, email: str, password: str) -> str:
        return self.call(
            "POST", "/api/auth/login", payload={"email": email, "password": password}
        )["access_token"]

    def parcels(self, branch_id: int, token: str) -> list[dict]:
        parcels = []
        for offset in range(0, 100000, 100):
            page = self.call(
                "GET", f"/branches/{branch_id}/parcels?offset={offset}&limit=100", token
            )
            checked(
                isinstance(page, list), "The parcel endpoint returned an invalid list."
            )
            parcels.extend(page)
            if len(page) < 100:
                return parcels
        raise DemoError("The demo parcel list exceeded the supported pagination range.")


def prepare(backend: Backend, args: argparse.Namespace, run_id: str) -> dict:
    """Create minimal real fixtures without editing completed shipments or policies."""
    manager_token = backend.login(args.email, args.password)
    manager = backend.call("GET", "/api/users/me", manager_token)
    checked(
        manager["role"] == "BRANCH_MANAGER",
        "The supplied login is not a Branch Manager.",
    )
    source_id = manager.get("branch_id")
    area = (manager.get("region") or "").strip()
    checked(
        bool(source_id and area), "The manager must have a branch and service region."
    )
    checked(
        source_id != args.destination_branch_id,
        "Choose a destination different from the manager's branch.",
    )
    original = backend.call("GET", f"/tracking/{args.tracking_id}")
    admin_token = backend.login(args.admin_email, args.admin_password)
    drivers = backend.call("GET", "/api/admin/staff?role=DRIVER", admin_token)
    driver = next(
        (
            user
            for user in drivers
            if user["branch_id"] == source_id
            and (user.get("region") or "").strip().casefold() == area.casefold()
            and user["status"] == "ACTIVE"
            and (user.get("license_number") or "").strip()
        ),
        None,
    )
    if driver is None:
        driver = backend.call(
            "POST",
            "/api/admin/staff",
            admin_token,
            {
                "full_name": "Sprint 3 Demo Driver",
                "email": f"sprint3.driver.{run_id}@example.com",
                "phone": "+971501234575",
                "password": args.password,
                "role": "DRIVER",
                "branch_id": source_id,
                "region": area,
                "license_number": f"DEMO-{run_id}"[:50],
            },
        )
    # Confirm the destination exists through its manager-scoped parcel endpoint.
    managers = backend.call("GET", "/api/admin/staff?role=BRANCH_MANAGER", admin_token)
    destination_manager = next(
        (
            user
            for user in managers
            if user["branch_id"] == args.destination_branch_id
            and user["status"] == "ACTIVE"
            and user.get("region")
        ),
        None,
    )
    checked(
        destination_manager is not None,
        "Destination branch needs an active manager with a configured region.",
    )
    destination_area = destination_manager["region"].strip()

    customer_password = secrets.token_urlsafe(24)
    backend.hidden.add(customer_password)
    customer_email = f"sprint3.demo.{run_id}@example.com"
    backend.call(
        "POST",
        "/api/auth/register",
        payload={
            "full_name": "Sprint 3 Demo Customer",
            "email": customer_email,
            "phone": "+971501234574",
            "password": customer_password,
            "region": area,
        },
    )
    customer_token = backend.login(customer_email, customer_password)

    def create_parcel(destination: str, label: str) -> dict:
        parcel = backend.call(
            "POST",
            "/api/shipments",
            customer_token,
            {
                "sender_name": "Sprint 3 Demo Sender",
                "sender_phone": "+971501234574",
                "receiver_name": "Sprint 3 Demo Receiver",
                "receiver_phone": "+971501234576",
                "pickup_address": f"Demo pickup, {area}",
                "delivery_address": f"Demo delivery, {destination}",
                "origin_region": area,
                "destination_region": destination,
                "weight_kg": "2.000",
                "shipment_type": "STANDARD",
            },
        )
        parcel_id = parcel["shipment_id"]
        current = next(
            (
                item
                for item in backend.parcels(source_id, manager_token)
                if item["shipment_id"] == parcel_id
            ),
            None,
        )
        if current is None:
            current = backend.call(
                "POST",
                "/branches/assign-shipment",
                manager_token,
                {"shipment_id": parcel_id},
            )
        checked(
            current["current_branch_id"] == source_id,
            "A demo parcel belongs to a different branch.",
        )
        for status in ("PICKED_UP", label):
            current = backend.call(
                "PATCH",
                f"/branches/shipments/{parcel_id}/status",
                manager_token,
                {"new_status": status, "note": "Sprint 3 demo preparation"},
            )
        return current

    assignment = create_parcel(area, "IN_TRANSIT")
    transfer = create_parcel(destination_area, "RECEIVED_AT_BRANCH")
    return {
        "manager_token": manager_token,
        "source_branch_id": source_id,
        "driver_id": driver["user_id"],
        "assignment": assignment,
        "transfer": transfer,
        "original_tracking": original,
        "destination_manager_email": destination_manager["email"],
    }


def record(args: argparse.Namespace) -> int:
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    prefix = output / f"sprint3_{run_id}"
    hidden = {args.password, args.admin_password}
    report: dict[str, Any] = {
        "status": "failed",
        "stage": "preparing demo data",
        "frontend": args.url,
        "viewport": VIEWPORT,
        "headless": False,
        "step_delay_seconds": args.delay,
        "steps": [],
        "api_setup_and_verification": [],
        "browser_requests": [],
        "browser_responses": [],
        "browser_errors": [],
        "data_note": "Two fresh parcels demonstrate assignment and transfer separately; OUT_FOR_DELIVERY cannot transfer. Original tracked shipment is preserved.",
    }
    browser = context = page = video = None
    exit_code = 1
    start = time.monotonic()

    def step(number: str, description: str) -> None:
        report["stage"] = description
        report["steps"].append(
            {
                "step": number,
                "description": description,
                "elapsed_seconds": round(time.monotonic() - start, 2),
            }
        )
        print(f"[{number}] {description}", flush=True)

    def pause(milliseconds: int | None = None) -> None:
        page.wait_for_timeout(
            milliseconds if milliseconds is not None else int(args.delay * 1000)
        )

    def show(selector: str) -> None:
        target = page.locator(selector)
        expect(target).to_be_visible()
        target.evaluate(
            "element => element.scrollIntoView({behavior: 'smooth', block: 'start'})"
        )
        pause()

    def fill(form: str, name: str, value: Any) -> None:
        field = page.locator(f'{form} [name="{name}"]')
        field.fill(str(value))
        pause()

    def action(
        button: str, path: str, method: str, message: str, expected: str
    ) -> dict:
        with page.expect_response(
            lambda response: (
                urlsplit(response.url).path == path
                and response.request.method == method
            )
        ) as pending:
            page.locator(button).click()
        response = pending.value
        data = response.json()
        checked(
            response.ok,
            f"UI {method} {path} failed ({response.status}): {data.get('detail', data)}",
        )
        expect(page.locator(message)).to_contain_text(expected)
        expect(page.locator("#toast")).to_be_visible()
        expect(page.locator("#toast")).to_contain_text(expected)
        expect(page.locator(button)).to_be_enabled()
        pause(2200)
        return data

    def screenshot(label: str) -> None:
        page.screenshot(path=str(prefix.with_name(prefix.name + f".{label}.png")))

    try:
        with (
            httpx.Client(base_url=args.api_url, timeout=20) as client,
            sync_playwright() as playwright,
        ):
            backend = Backend(client, report, hidden)
            print(
                "Preparing two live demo parcels through the existing API...",
                flush=True,
            )
            fixtures = prepare(backend, args, run_id)
            assignment_id = fixtures["assignment"]["shipment_id"]
            transfer_id = fixtures["transfer"]["shipment_id"]
            driver_id = fixtures["driver_id"]
            report.update(
                assignment_shipment=projection(fixtures["assignment"]),
                transfer_shipment=projection(fixtures["transfer"]),
                driver_id=driver_id,
                source_branch_id=fixtures["source_branch_id"],
                destination_branch_id=args.destination_branch_id,
                original_tracking_id=args.tracking_id,
                original_tracking_status=fixtures["original_tracking"][
                    "current_status"
                ],
            )
            print(
                f"Demo parcels: assignment/status={assignment_id}; transfer={transfer_id}; driver={driver_id}",
                flush=True,
            )
            try:
                step("1", "Open the frontend in headed Chromium at 1280x720")
                browser = playwright.chromium.launch(headless=False, slow_mo=160)
                context = browser.new_context(
                    viewport=VIEWPORT,
                    record_video_dir=str(output),
                    record_video_size=VIEWPORT,
                    locale="en-US",
                    timezone_id="Asia/Dubai",
                    reduced_motion="reduce",
                )
                page = context.new_page()
                video = page.video
                page.set_default_timeout(20_000)
                page.set_default_navigation_timeout(30_000)
                page.on("dialog", lambda dialog: dialog.accept())
                page.on(
                    "pageerror",
                    lambda error: report["browser_errors"].append(
                        redact(str(error), hidden)
                    ),
                )

                def api_request(request: Any) -> None:
                    if request.url.startswith(args.api_url + "/"):
                        try:
                            payload = (
                                request.post_data_json if request.post_data else None
                            )
                        except (ValueError, PlaywrightError):
                            payload = "[Non-JSON request]"
                        report["browser_requests"].append(
                            redact(
                                {
                                    "method": request.method,
                                    "path": urlsplit(request.url).path,
                                    "payload": payload,
                                    "authorization_present": "authorization"
                                    in request.headers,
                                },
                                hidden,
                            )
                        )

                def api_response(response: Any) -> None:
                    if (
                        response.url.startswith(args.api_url + "/")
                        and response.request.method != "OPTIONS"
                    ):
                        try:
                            body = response.json()
                        except (ValueError, PlaywrightError):
                            body = None
                        if isinstance(body, dict) and body.get("access_token"):
                            hidden.add(body["access_token"])
                        report["browser_responses"].append(
                            redact(
                                {
                                    "method": response.request.method,
                                    "path": urlsplit(response.url).path,
                                    "status": response.status,
                                    "response": projection(body),
                                },
                                hidden,
                            )
                        )

                page.on("request", api_request)
                page.on("response", api_response)
                response = page.goto(args.url, wait_until="domcontentloaded")
                checked(
                    response is not None and response.ok,
                    "The frontend did not load successfully.",
                )
                expect(page.locator("#hero-title")).to_be_visible()
                step("2", "Show the opening UI for two seconds")
                pause(2000)
                screenshot("opening")

                step("3", "Sign in as the Branch Manager")
                show("#login-card")
                page.locator("#login-email").fill(args.email)
                pause()
                page.locator("#login-password").fill(args.password)
                pause()
                with page.expect_response(
                    lambda response: (
                        urlsplit(response.url).path == "/api/auth/login"
                        and response.request.method == "POST"
                    )
                ) as login_response:
                    page.locator("#login-button").click()
                login = login_response.value.json()
                checked(
                    login_response.value.ok,
                    f"Login failed: {login.get('detail', 'Unknown error')}",
                )
                checked(
                    login.get("role") == "BRANCH_MANAGER",
                    "Login did not return the Branch Manager role.",
                )
                expect(page.locator("#account-session")).to_be_visible()
                step("4", "Show the signed-in account for two seconds")
                pause(2000)

                step(
                    "5-6", "Show the Branch Manager Dashboard and its real parcel table"
                )
                show("#manager-dashboard")
                assignment_row = page.locator("#parcels-body tr").filter(
                    has_text=fixtures["assignment"]["tracking_id"]
                )
                transfer_row = page.locator("#parcels-body tr").filter(
                    has_text=fixtures["transfer"]["tracking_id"]
                )
                expect(assignment_row).to_have_count(1)
                expect(transfer_row).to_have_count(1)
                expect(assignment_row).to_contain_text("In transit")
                screenshot("parcels")
                pause()

                step("7", f"Receive shipment {assignment_id} through the status form")
                show("#status-form")
                fill("#status-form", "shipment_id", assignment_id)
                page.locator('#status-form [name="new_status"]').select_option(
                    "RECEIVED_AT_BRANCH"
                )
                pause()
                fill(
                    "#status-form", "note", "Arrived at the branch - Sprint 3 live demo"
                )
                received = action(
                    "#status-button",
                    f"/branches/shipments/{assignment_id}/status",
                    "PATCH",
                    "#status-message",
                    "Shipment status updated successfully",
                )
                checked(
                    received["current_status"] == "RECEIVED_AT_BRANCH",
                    "Receipt status did not persist.",
                )
                expect(assignment_row).to_contain_text("Received at branch")
                screenshot("status-updated")

                step(
                    "8-9",
                    "Show public tracking and its history for the requested tracking ID",
                )
                show("#public-tracking")
                page.locator("#tracking-input").fill(args.tracking_id)
                pause()
                with page.expect_response(
                    lambda response: (
                        urlsplit(response.url).path == f"/tracking/{args.tracking_id}"
                    )
                ) as tracked:
                    page.locator("#track-button").click()
                checked(
                    tracked.value.ok,
                    f"Public tracking failed with HTTP {tracked.value.status}.",
                )
                checked(
                    "authorization" not in tracked.value.request.headers,
                    "Public tracking sent an Authorization header.",
                )
                expect(page.locator("#tracking-result")).to_be_visible()
                expect(page.locator("#tracked-id")).to_have_text(args.tracking_id)
                expect(page.locator("#tracking-history li")).to_have_count(
                    len(fixtures["original_tracking"]["history"])
                )
                pause(3000)
                show("#tracking-result")
                pause(3000)
                screenshot("tracking-history")

                step("10-11", f"Assign driver {driver_id} to shipment {assignment_id}")
                show("#manager-dashboard")
                show("#assign-driver-form")
                fill("#assign-driver-form", "shipment_id", assignment_id)
                fill("#assign-driver-form", "driver_id", driver_id)
                assigned = action(
                    "#assign-driver-button",
                    "/branches/assign-driver",
                    "POST",
                    "#assign-driver-message",
                    "Driver assigned successfully",
                )
                checked(
                    assigned["assigned_driver_id"] == driver_id
                    and assigned["current_status"] == "OUT_FOR_DELIVERY",
                    "Driver assignment did not set OUT_FOR_DELIVERY and the selected driver.",
                )
                screenshot("driver-assigned")

                step(
                    "12",
                    f"Transfer separate shipment {transfer_id} to branch {args.destination_branch_id}",
                )
                show("#transfer-form")
                fill("#transfer-form", "shipment_id", transfer_id)
                fill("#transfer-form", "to_branch_id", args.destination_branch_id)
                transferred = action(
                    "#transfer-button",
                    "/branches/transfer",
                    "POST",
                    "#transfer-message",
                    "Shipment transferred successfully",
                )
                checked(
                    transferred["current_branch_id"] == args.destination_branch_id
                    and transferred["current_status"] == "IN_TRANSIT",
                    "Transfer response does not match the destination.",
                )
                expect(transfer_row).to_have_count(0)
                screenshot("transferred")

                step("13", "Show the final branch parcel table and driver assignment")
                show("#manager-dashboard")
                expect(assignment_row).to_contain_text("Out for delivery")
                expect(assignment_row.locator("td").nth(5)).to_have_text(str(driver_id))
                pause(3000)
                screenshot("final")
                final_parcels = backend.parcels(
                    fixtures["source_branch_id"], fixtures["manager_token"]
                )
                final_assignment = next(
                    item
                    for item in final_parcels
                    if item["shipment_id"] == assignment_id
                )
                checked(
                    final_assignment["assigned_driver_id"] == driver_id,
                    "Final parcel GET did not confirm driver assignment.",
                )
                checked(
                    not any(
                        item["shipment_id"] == transfer_id for item in final_parcels
                    ),
                    "Transferred parcel is still in the source branch.",
                )
                transfer_tracking = backend.call(
                    "GET", f"/tracking/{fixtures['transfer']['tracking_id']}"
                )
                checked(
                    transfer_tracking["current_status"] == "IN_TRANSIT",
                    "Public tracking did not confirm the transfer status.",
                )
                checked(
                    backend.call("GET", f"/tracking/{args.tracking_id}")
                    == fixtures["original_tracking"],
                    "The original tracked shipment changed during the demo.",
                )
                checked(
                    not report["browser_errors"],
                    "The page raised a JavaScript error; see the evidence file.",
                )
                report.update(
                    status="success",
                    stage="complete",
                    final_assignment=projection(final_assignment),
                    final_transfer=projection(transferred),
                    original_shipment_unchanged=True,
                    public_tracking_without_authorization=True,
                )
                exit_code = 0
            except (Exception, KeyboardInterrupt):
                if page is not None and not page.is_closed():
                    try:
                        screenshot("error")
                        report["error_screenshot"] = str(
                            prefix.with_name(prefix.name + ".error.png")
                        )
                        pause(3000)
                    except (PlaywrightError, OSError):
                        pass
                raise
            finally:
                # Closing the context finalizes Playwright's video, even after an exception.
                if context is not None:
                    try:
                        context.close()
                    except PlaywrightError as error:
                        report["video_error"] = str(error)
                if video is not None:
                    try:
                        destination = prefix.with_suffix(
                            ".webm" if exit_code == 0 else ".failed.webm"
                        )
                        video.save_as(str(destination))
                        video.delete()
                        report["video"] = str(destination)
                        checked(
                            destination.stat().st_size > 0,
                            "The recording file is empty.",
                        )
                    except (PlaywrightError, OSError, DemoError) as error:
                        report["video_error"] = str(error)
                if browser is not None:
                    try:
                        browser.close()
                    except PlaywrightError as error:
                        report["video_error"] = str(error)
                if report.get("video_error"):
                    report["status"] = "failed"
                    exit_code = 1
    except (
        DemoError,
        httpx.HTTPError,
        PlaywrightError,
        AssertionError,
        OSError,
        KeyError,
        ValueError,
    ) as error:
        if isinstance(error, PlaywrightTimeoutError):
            message = "Timed out waiting for a field or response. Check the frontend selectors and running API."
        else:
            message = str(error)
        report["error"] = redact(message, hidden)
        report["status"] = "failed"
        print(f"Demo stopped during '{report['stage']}': {report['error']}", flush=True)
        exit_code = 1
    except KeyboardInterrupt:
        report.update(status="failed", error="Recording interrupted by the user.")
        exit_code = 1
    finally:
        report["elapsed_seconds"] = round(time.monotonic() - start, 2)
        prefix.with_suffix(".json").write_text(
            json.dumps(redact(report, hidden), indent=2), encoding="utf-8"
        )
        if report.get("video"):
            print("[14] Browser closed; recording finalized.", flush=True)
        else:
            print("The recording could not start; see the evidence file.", flush=True)
        if report.get("video"):
            print(f"Video: {report['video']}", flush=True)
        print(f"Evidence: {prefix.with_suffix('.json')}", flush=True)
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5173/index.html")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--email", default=os.getenv("MOVEXA_DEMO_EMAIL", "manager1@movexa.com")
    )
    parser.add_argument(
        "--password", default=os.getenv("MOVEXA_DEMO_PASSWORD", "password123")
    )
    parser.add_argument(
        "--admin-email",
        default=os.getenv("MOVEXA_DEMO_ADMIN_EMAIL", "admin2@movexa.com"),
    )
    parser.add_argument(
        "--admin-password",
        default=os.getenv("MOVEXA_DEMO_ADMIN_PASSWORD", "password123"),
    )
    parser.add_argument("--destination-branch-id", type=int, default=2)
    parser.add_argument("--tracking-id", default=DEFAULT_TRACKING_ID)
    parser.add_argument("--delay", type=float, default=2.2)
    parser.add_argument(
        "--output-dir", type=Path, default=Path(__file__).parent / "recordings"
    )
    args = parser.parse_args()
    args.api_url = args.api_url.rstrip("/")
    if urlsplit(args.api_url).hostname not in {"localhost", "127.0.0.1"}:
        parser.error("Demo fixture creation is limited to the local backend.")
    if not 2 <= args.delay <= 3 or args.destination_branch_id < 1:
        parser.error(
            "Use a delay between 2 and 3 seconds and a positive destination branch ID."
        )
    return record(args)


if __name__ == "__main__":
    sys.exit(main())
