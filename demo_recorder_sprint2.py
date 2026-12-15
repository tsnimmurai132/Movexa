r"""Record the real Sprint 2 UI with headed Playwright Chromium.

Run from the backend directory:
    .\venv\Scripts\python.exe demo_recorder_sprint2.py --create-demo-customer

The supplied superadmin is tried first. Shipment endpoints require CUSTOMER, so
--create-demo-customer explicitly registers a fresh local demo customer and uses
it for the shipment steps. Each successful run leaves one customer and shipment.
Use --email/--password (or MOVEXA_DEMO_EMAIL/MOVEXA_DEMO_PASSWORD) for another user.
Passwords and tokens are never written to the artifacts or console.
Browser console messages and actual API request/response events are printed and
saved to a .console.log file. JSON results include sanitized network evidence.

Native browser alerts are outside the page viewport recorded by Playwright.
The real alert is accepted and the page's own success message is shown for three
seconds. No confirmation UI is injected and no API responses are modified.
Videos are finalized even when a step fails; failures also save a screenshot.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    from playwright.sync_api import (
        APIRequestContext,
        Dialog,
        Page,
        expect,
        sync_playwright,
    )
    from playwright.sync_api import (
        Error as PlaywrightError,
    )
    from playwright.sync_api import (
        TimeoutError as PlaywrightTimeoutError,
    )
except ImportError:
    raise SystemExit(
        "Playwright is missing. Run: python -m pip install playwright\n"
        "Then: python -m playwright install chromium"
    ) from None


VIEWPORT = {"width": 1280, "height": 720}
STEP_DELAY_MS = 2200
SAMPLE_FIELDS = {
    "sender_name": "Test Sender",
    "sender_phone": "+971 501234567",
    "origin_address": "Demo Pickup, Dubai Marina, Dubai",
    "origin_region": "Dubai",
    "receiver_name": "Test Receiver",
    "receiver_phone": "+971 509876543",
    "dest_address": "Demo Delivery, Al Reem Island, Abu Dhabi",
    "dest_region": "Abu Dhabi",
    "weight": "5",
}


class DemoError(RuntimeError):
    """A clear, expected demo failure rather than an unhandled traceback."""


def log(message: str) -> None:
    print(message, flush=True)


def redact_log_data(value: Any, secrets_to_hide: set[str]) -> Any:
    """Sanitize diagnostic copies, including validation errors and free text."""
    if isinstance(value, str):
        safe = re.sub(
            r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b",
            "[REDACTED]",
            value,
        )
        for secret in sorted(secrets_to_hide, key=len, reverse=True):
            if secret:
                safe = safe.replace(secret, "[REDACTED]")
        return safe
    if isinstance(value, list):
        return [redact_log_data(item, secrets_to_hide) for item in value]
    if isinstance(value, dict):
        sensitive = {
            "password",
            "authorization",
            "accesstoken",
            "refreshtoken",
            "token",
            "jwt",
        }

        def is_sensitive(key: Any) -> bool:
            return str(key).lower().replace("_", "").replace("-", "") in sensitive

        result = {}
        for key, item in value.items():
            credential_input = key == "input" and any(
                is_sensitive(part) for part in value.get("loc", [])
            )
            if is_sensitive(key) or credential_input:
                result[key] = (
                    "Bearer [REDACTED]"
                    if str(key).lower() == "authorization"
                    and isinstance(item, str)
                    and item.startswith("Bearer ")
                    else "[REDACTED]"
                )
            else:
                result[key] = redact_log_data(item, secrets_to_hide)
        return result
    return value


def pause(page: Page, milliseconds: int = STEP_DELAY_MS) -> None:
    # These deliberate waits provide viewing time, not application readiness.
    page.wait_for_timeout(milliseconds)


def response_data(response: Any, operation: str) -> dict[str, Any]:
    try:
        data = response.json()
    except (ValueError, PlaywrightError):
        raise DemoError(
            f"{operation} returned HTTP {response.status} with a non-JSON body."
        ) from None
    if not response.ok:
        detail = (
            data.get("detail", "No error detail")
            if isinstance(data, dict)
            else "No error detail"
        )
        raise DemoError(f"{operation} failed (HTTP {response.status}): {detail}")
    if not isinstance(data, dict):
        raise DemoError(f"{operation} returned an unexpected response format.")
    return data


def create_demo_customer(api: APIRequestContext, run_id: str) -> tuple[str, str]:
    email = f"sprint2.demo.{run_id}@example.com"
    password = secrets.token_urlsafe(24)
    response = api.post(
        "/api/auth/register",
        data={
            "full_name": "Sprint 2 Demo Customer",
            "email": email,
            "phone": "+971 501234567",
            "password": password,
            "region": "Dubai",
            "address": "Demo Pickup, Dubai Marina, Dubai",
        },
    )
    data = response_data(response, "Demo customer registration")
    if data.get("role") != "CUSTOMER":
        raise DemoError("Registration did not create a CUSTOMER account.")
    log("Created a local demo customer for the shipment steps.")
    return email, password


def sign_in(page: Page, email: str, password: str, api_origin: str) -> str:
    page.locator("#login-card").scroll_into_view_if_needed()
    pause(page)
    page.locator("#login-email").fill(email)
    pause(page)
    page.locator("#login-password").fill(password)
    pause(page)
    with page.expect_response(
        lambda response: (
            response.url == f"{api_origin}/api/auth/login"
            and response.request.method == "POST"
        )
    ) as login_response:
        page.locator("#login-button").click()
    data = response_data(login_response.value, "Login")
    # Show either the signed-in state or the page's customer-role message.
    pause(page, 2000)
    role = data.get("role", "UNKNOWN")
    if role != "CUSTOMER":
        return str(role)
    page.wait_for_function(
        "Boolean(localStorage.getItem('token') || localStorage.getItem('access_token'))"
    )
    expect(page.locator("#account-session")).to_be_visible()
    expect(page.locator("#session-label")).to_have_text("Signed in")
    return role


def record(args: argparse.Namespace) -> int:
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    prefix = output_dir / f"sprint2_{run_id}"
    report: dict[str, Any] = {"status": "failed", "stage": "starting", "url": args.url}
    exit_code = 1
    secrets_to_hide = {args.password}
    observed_login_token = ""
    network_events: list[dict[str, Any]] = []
    console_path = prefix.with_suffix(".console.log")
    report.update(console_log=str(console_path), network_events=network_events)

    with (
        console_path.open("w", encoding="utf-8") as transcript,
        sync_playwright() as playwright,
    ):

        def emit(source: str, details: Any) -> Any:
            safe = redact_log_data(details, secrets_to_hide)
            text = (
                safe if isinstance(safe, str) else json.dumps(safe, ensure_ascii=False)
            )
            line = f"[{source}] {text}"
            log(line)
            transcript.write(line + "\n")
            transcript.flush()
            return safe

        def is_api(url: str) -> bool:
            return url.startswith(f"{args.api_url}/api/")

        def capture_request(request: Any) -> None:
            if not is_api(request.url):
                return
            headers = request.headers
            authorization = headers.get("authorization", "")
            try:
                payload = request.post_data_json if request.post_data else None
            except (ValueError, PlaywrightError):
                payload = "[Non-JSON body omitted]"
            details = {
                "phase": "request",
                "method": request.method,
                "url": request.url,
                "headers": {
                    key: headers[key]
                    for key in ("accept", "content-type", "authorization")
                    if key in headers
                },
                "payload": payload,
                "authorization_present": bool(authorization),
            }
            # The automatic history GET may start before its login response body
            # observer finishes. Compare tokens after sign_in has completed,
            # on the shipment POST whose authorization this demo verifies.
            if (
                request.method == "POST"
                and request.url == f"{args.api_url}/api/shipments"
            ):
                details["authorization_matches_login_token"] = bool(
                    observed_login_token
                    and authorization == f"Bearer {observed_login_token}"
                )
            network_events.append(emit("network:request", details))

        def capture_response(response: Any) -> None:
            nonlocal observed_login_token
            if not is_api(response.url):
                return
            try:
                body = response.json() if response.status != 204 else None
            except (ValueError, PlaywrightError):
                body = "[Non-JSON response omitted]"
            if (
                response.url == f"{args.api_url}/api/auth/login"
                and response.ok
                and isinstance(body, dict)
            ):
                observed_login_token = body.get("access_token", "")
                if observed_login_token:
                    secrets_to_hide.add(observed_login_token)
            details = {
                "phase": "response",
                "method": response.request.method,
                "url": response.url,
                "status": response.status,
                "access_control_allow_origin": response.headers.get(
                    "access-control-allow-origin"
                ),
                "body": body,
            }
            network_events.append(emit("network:response", details))

        browser = context = page = video = None
        try:
            log("[1/8] Opening the UI (headed Chromium, 1280x720).")
            browser = playwright.chromium.launch(headless=False, slow_mo=150)
            context = browser.new_context(
                viewport=VIEWPORT,
                record_video_dir=str(output_dir),
                record_video_size=VIEWPORT,
                locale="en-US",
            )
            page = context.new_page()
            video = page.video
            page.set_default_timeout(15_000)
            page.set_default_navigation_timeout(30_000)
            # Subscribe before navigation: console logs alone cannot prove HTTP traffic.
            page.on(
                "console",
                lambda message: emit(
                    f"browser:{message.type}",
                    message.text
                    if message.type == "log"
                    else {"text": message.text, "location": message.location},
                ),
            )
            page.on("request", capture_request)
            page.on("response", capture_response)
            page.on(
                "requestfailed",
                lambda request: (
                    emit(
                        "network:failed",
                        {
                            "method": request.method,
                            "url": request.url,
                            "error": request.failure,
                        },
                    )
                    if is_api(request.url)
                    else None
                ),
            )
            page.on("pageerror", lambda error: emit("browser:pageerror", str(error)))

            # Install before any action can trigger an alert, avoiding modal stalls.
            def accept_dialog(dialog: Dialog) -> None:
                dialog.accept()

            page.on("dialog", accept_dialog)
            report["stage"] = "opening frontend"
            response = page.goto(args.url, wait_until="domcontentloaded")
            if response is None or not response.ok:
                raise DemoError(
                    "The frontend did not return a successful HTTP response."
                )
            expect(page.locator("#hero-title")).to_be_visible()
            pause(page, 2000)

            log("[2/8] Signing in with the supplied account.")
            report["stage"] = "login"
            role = sign_in(page, args.email, args.password, args.api_url)
            report["initial_role"] = role
            if role != "CUSTOMER":
                log(
                    f"The supplied account is {role}; shipment creation requires CUSTOMER."
                )
                if not args.create_demo_customer:
                    raise DemoError(
                        f"The supplied account is {role}. This page and API require CUSTOMER "
                        "for shipments. Run with --create-demo-customer or provide customer "
                        "credentials using --email and --password. Authorization was preserved."
                    )
                # Explicit opt-in; register through the real API, not the database.
                report["stage"] = "creating demo customer"
                api = playwright.request.new_context(
                    base_url=args.api_url, timeout=15_000
                )
                try:
                    email, password = create_demo_customer(api, run_id)
                finally:
                    api.dispose()
                secrets_to_hide.add(password)
                role = sign_in(page, email, password, args.api_url)
                if role != "CUSTOMER":
                    raise DemoError(
                        "Demo customer sign-in did not return the CUSTOMER role."
                    )
            report["shipment_role"] = role
            stored_token = page.evaluate(
                "localStorage.getItem('token') || localStorage.getItem('access_token')"
            )
            if not observed_login_token or stored_token != observed_login_token:
                raise DemoError(
                    "The stored JWT does not match the actual login response."
                )
            report["stored_token_matches_login_response"] = True

            log("[3/8] Opening Create Shipment.")
            report["stage"] = "opening shipment form"
            page.locator('nav a[href="#create-title"]').click()
            expect(page.locator("#shipment-form")).to_be_visible()
            pause(page)

            log("[4/8] Filling sender, receiver, addresses, regions, and 5 kg weight.")
            report["stage"] = "filling shipment form"
            for name, value in SAMPLE_FIELDS.items():
                page.locator(f'#shipment-form input[name="{name}"]').fill(value)
                pause(page)
            page.locator('input[name="shipment_type"][value="STANDARD"]').check()
            pause(page)
            if not page.locator("#shipment-form").evaluate(
                "form => form.reportValidity()"
            ):
                raise DemoError("A shipment field failed browser validation.")

            log("[5/8] Creating the shipment through the live API.")
            report["stage"] = "creating shipment"
            with (
                page.expect_response(
                    lambda response: (
                        response.url == f"{args.api_url}/api/shipments"
                        and response.request.method == "POST"
                    )
                ) as shipment_response,
                page.expect_event("dialog") as alert_event,
            ):
                page.locator("#create-shipment").click()
            shipment = response_data(shipment_response.value, "Shipment creation")
            tracking_id = shipment.get("tracking_id")
            if not tracking_id or shipment.get("cost") is None:
                raise DemoError("Creation response is missing the tracking ID or cost.")
            report.update(
                tracking_id=tracking_id,
                cost=shipment["cost"],
                currency=shipment.get("currency"),
                shipment_id=shipment.get("shipment_id"),
            )
            message = alert_event.value.message
            if str(tracking_id) not in message or str(shipment["cost"]) not in message:
                raise DemoError("The actual alert does not match the created shipment.")

            log("[6/8] Showing the real success message for three seconds.")
            report["stage"] = "showing confirmation"
            confirmation = page.locator("#shipment-message")
            expect(confirmation).to_have_text(message)
            confirmation.scroll_into_view_if_needed()
            pause(page, 3000)
            page.screenshot(path=str(prefix.with_suffix(".confirmation.png")))

            log("[7/8] Showing the newly created shipment in My Shipments.")
            report["stage"] = "verifying shipment history"
            row = page.locator("#shipments-body tr").filter(has_text=str(tracking_id))
            expect(row).to_have_count(1)
            page.locator("#my-shipments-title").scroll_into_view_if_needed()
            pause(page)
            row.scroll_into_view_if_needed()
            expect(row).to_be_visible()
            expect(row).to_contain_text(str(shipment["cost"]))
            expect(row).to_contain_text("Created")
            pause(page, 3000)
            page.screenshot(path=str(prefix.with_suffix(".shipments.png")))
            authorized_creation = any(
                event["phase"] == "request"
                and event["method"] == "POST"
                and event["url"] == f"{args.api_url}/api/shipments"
                and event["authorization_matches_login_token"]
                for event in network_events
            )
            history_contains_shipment = any(
                event["phase"] == "response"
                and event["method"] == "GET"
                and event["url"].startswith(
                    f"{args.api_url}/api/shipments/my-shipments?"
                )
                and event["status"] == 200
                and isinstance(event["body"], list)
                and any(
                    item.get("tracking_id") == tracking_id for item in event["body"]
                )
                for event in network_events
            )
            if not authorized_creation or not history_contains_shipment:
                raise DemoError(
                    "Network evidence did not confirm the bearer token and persisted shipment."
                )
            report["network_verified"] = True
            emit(
                "verification",
                {
                    "stored_jwt_matches_login_response": True,
                    "shipment_bearer_matches_login_token": authorized_creation,
                    "created_tracking_id_returned_by_history_get": history_contains_shipment,
                    "tracking_id": tracking_id,
                    "cost": shipment["cost"],
                },
            )
            report.update(status="success", stage="complete")
            exit_code = 0
            log(
                f"Verified shipment {tracking_id}: {shipment.get('currency')} {shipment['cost']}."
            )
        except (DemoError, PlaywrightError, AssertionError, OSError) as error:
            if isinstance(error, PlaywrightTimeoutError):
                message = (
                    "Timed out waiting for a page field or API response. "
                    "Check that the running frontend matches index.html and the backend is reachable."
                )
            else:
                message = str(error)
            message = redact_log_data(message, secrets_to_hide)
            report["error"] = message
            log(f"Demo stopped during '{report['stage']}': {message}")
            if page is not None and not page.is_closed():
                try:
                    page.screenshot(
                        path=str(prefix.with_suffix(".error.png")), full_page=True
                    )
                    pause(page, 3000)
                except (PlaywrightError, OSError):
                    pass
        except KeyboardInterrupt:
            report["error"] = "Recording interrupted by the user."
            log(report["error"])
        finally:
            log("[8/8] Closing the browser and saving the recording.")
            # A graceful context close is required to flush the video to disk.
            if context is not None:
                try:
                    context.close()
                except PlaywrightError as error:
                    report["video_error"] = str(error)
            if video is not None:
                try:
                    video_path = video.path()
                    suffix = ".webm" if exit_code == 0 else ".failed.webm"
                    destination = prefix.with_suffix(suffix)
                    video_path.replace(destination)
                    report["video"] = str(destination)
                    log(f"Video saved: {destination}")
                except (PlaywrightError, OSError) as error:
                    report["video_error"] = str(error)
            if browser is not None:
                try:
                    browser.close()
                except PlaywrightError:
                    pass
            if "video_error" in report:
                report["status"] = "failed"
                exit_code = 1
                log(f"Video finalization failed: {report['video_error']}")
            prefix.with_suffix(".json").write_text(
                json.dumps(redact_log_data(report, secrets_to_hide), indent=2),
                encoding="utf-8",
            )
            log(f"Console and HTTP log saved: {console_path}")
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5173/index.html")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--email", default=os.getenv("MOVEXA_DEMO_EMAIL", "superadmin@movexa.com")
    )
    parser.add_argument(
        "--password", default=os.getenv("MOVEXA_DEMO_PASSWORD", "password123")
    )
    parser.add_argument(
        "--create-demo-customer",
        action="store_true",
        help="If the initial user is not a customer, register one local demo customer for shipment creation.",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=Path(__file__).parent / "recordings"
    )
    args = parser.parse_args()
    args.api_url = args.api_url.rstrip("/")
    if args.create_demo_customer and urlsplit(args.api_url).hostname not in {
        "127.0.0.1",
        "localhost",
    }:
        parser.error("--create-demo-customer is limited to the local demo API.")
    return record(args)


if __name__ == "__main__":
    sys.exit(main())
