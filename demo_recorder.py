"""Record superadmin login in the frontend and Swagger in one continuous video.

Run from backend/: python demo_recorder.py
Use the existing SUPER_ADMIN_EMAIL / SUPER_ADMIN_PASSWORD from backend/.env,
or override them with DEMO_EMAIL / DEMO_PASSWORD in the environment.
The API routes and configured PostgreSQL port are checked before Chromium opens.
"""

import json
import os
import re
import socket
from pathlib import Path

from playwright.sync_api import (
    APIRequestContext,
    Page,
    Response,
    expect,
    sync_playwright,
)
from playwright.sync_api import (
    Error as PlaywrightError,
)

FRONTEND_PATH = Path(__file__).with_name("index.html").resolve()
FRONTEND_URL = FRONTEND_PATH.as_uri()
API_BASE_URL = "http://127.0.0.1:8000"
LOGIN_PATH = "/api/auth/login"


def pause(page: Page, seconds: int = 2) -> None:
    page.wait_for_timeout(seconds * 1000)


def demo_credentials() -> tuple[str, str]:
    from app.core.config import settings

    return (
        os.environ.get("DEMO_EMAIL")
        or settings.super_admin_email
        or "superadmin@movexa.com",
        os.environ.get("DEMO_PASSWORD")
        or settings.super_admin_password
        or "password123",
    )


def verify_api(api: APIRequestContext) -> None:
    """Check that the running server exposes the login operation."""
    try:
        response = api.get(f"{API_BASE_URL}/openapi.json", timeout=5_000)
    except PlaywrightError:
        raise RuntimeError(
            f"FastAPI is not responding at {API_BASE_URL}. Start it from backend/ "
            "in another terminal: python -m uvicorn app.main:app "
            "--host 127.0.0.1 --port 8000 --reload"
        ) from None

    try:
        if response.status != 200:
            raise RuntimeError(
                f"The server at {API_BASE_URL} returned {response.status} for "
                "/openapi.json. Start the Movexa FastAPI application on port 8000."
            )
        try:
            schema = response.json()
        except ValueError:
            raise RuntimeError(
                "The server did not return a valid OpenAPI document."
            ) from None
        paths = schema.get("paths", {}) if isinstance(schema, dict) else {}
        if "post" not in paths.get(LOGIN_PATH, {}):
            raise RuntimeError(
                f"The running API does not expose POST {LOGIN_PATH}. "
                "Restart the Movexa backend with app.main:app on port 8000."
            )
    finally:
        response.dispose()
    print(f"API is running; POST {LOGIN_PATH} verified in its OpenAPI schema.")


def verify_database_port() -> None:
    """Catch a stopped PostgreSQL database before opening the login demo."""
    from app.core.config import settings
    from sqlalchemy.engine import make_url

    database_url = make_url(settings.database_url)
    if database_url.get_backend_name() != "postgresql":
        return
    database_host = database_url.host or "localhost"
    database_port = database_url.port or 5432
    try:
        with socket.create_connection((database_host, database_port), timeout=3):
            pass
    except OSError:
        raise RuntimeError(
            f"FastAPI is running, but PostgreSQL at {database_host}:{database_port} "
            "is unreachable. Start Docker and run 'docker start movexa-db' "
            "for the database configured by backend/.env before recording."
        ) from None


def superadmin_token(response: Response) -> str:
    if response.status != 200:
        raise RuntimeError(f"Login failed with HTTP {response.status}.")
    payload = response.json()
    if payload.get("role") != "SUPER_ADMIN":
        raise RuntimeError("The login account is not a superadmin.")
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise RuntimeError("The login response did not contain an access token.")
    return token


def record_login(page: Page, email: str, password: str) -> str:
    """Submit the loaded frontend and wait for its success alert and saved JWT."""
    pause(page)
    page.locator("#login-email").fill(email)
    pause(page)
    page.locator("#login-password").fill(password)
    pause(page)

    form = page.locator("#login-form")
    with page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and response.url == f"{API_BASE_URL}{LOGIN_PATH}"
        ),
        timeout=30_000,
    ) as pending_response:
        form.get_by_role("button", name="Login", exact=True).click()

    response = pending_response.value
    alert = form.get_by_role("alert")
    expect(alert).to_have_attribute(
        "data-kind", re.compile(r"^(success|error)$"), timeout=20_000
    )
    alert.scroll_into_view_if_needed()
    if response.status != 200 or alert.get_attribute("data-kind") != "success":
        pause(page, 3)
        raise RuntimeError(f"Login failed: {alert.inner_text()}")

    expect(alert).to_contain_text("Login successful!")
    expected_token = superadmin_token(response)
    token = page.evaluate("localStorage.getItem('access_token')")
    if not token or token != expected_token:
        raise RuntimeError("The API login token was not saved in localStorage.")
    pause(page, 3)
    print("Real API login succeeded; success alert and saved JWT verified.")
    return token


def record_swagger_login(page: Page, email: str, password: str) -> None:
    page.goto(f"{API_BASE_URL}/docs", wait_until="domcontentloaded")
    pause(page)
    operation = (
        page.locator(".opblock.opblock-post")
        .filter(
            has=page.locator(".opblock-summary-path").filter(
                has_text=re.compile(rf"^{re.escape(LOGIN_PATH)}$")
            )
        )
        .first
    )
    operation.locator(".opblock-summary").scroll_into_view_if_needed()
    operation.locator(".opblock-summary").click()
    pause(page)
    operation.get_by_role("button", name="Try it out", exact=True).click()
    pause(page)
    operation.locator("textarea.body-param__text").fill(
        json.dumps({"email": email, "password": password}, indent=2)
    )
    pause(page)
    with page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and response.url == f"{API_BASE_URL}{LOGIN_PATH}"
        ),
        timeout=30_000,
    ) as pending_response:
        operation.get_by_role("button", name="Execute", exact=True).click()

    response = pending_response.value
    response.finished()
    operation.locator(".live-responses-table").scroll_into_view_if_needed()
    pause(page, 3)
    superadmin_token(response)
    print("Swagger superadmin login succeeded; access token displayed for 3 seconds.")


def main() -> None:
    if not FRONTEND_PATH.is_file():
        raise FileNotFoundError(f"Frontend file not found: {FRONTEND_PATH}")

    with sync_playwright() as playwright:
        api = playwright.request.new_context()
        try:
            verify_api(api)
            verify_database_port()
        finally:
            api.dispose()
        email, password = demo_credentials()
        browser = playwright.chromium.launch(headless=False)
        try:
            context = browser.new_context(
                record_video_dir="recordings/",
                record_video_size={"width": 1280, "height": 720},
                viewport={"width": 1280, "height": 720},
            )
            video = None
            try:
                page = context.new_page()
                video = page.video
                page.goto(FRONTEND_URL, wait_until="domcontentloaded")
                record_login(page, email, password)
                record_swagger_login(page, email, password)
            finally:
                # Closing the context finishes writing the continuous recording.
                context.close()
                if video is not None:
                    print(f"Video saved to: {video.path()}")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
