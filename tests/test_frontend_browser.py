"""Exercise the shipped HTML in Chromium against the real FastAPI contracts."""

from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from tests.conftest import TEST_PASSWORD


def test_sprint3_browser_flow(client, make_user, make_parcel, branch, tmp_path):
    manager = make_user("BRANCH_MANAGER", region="Dubai")
    admin = make_user("ADMIN")
    driver = make_user("DRIVER", region="Dubai", license_number="DXB-1234")
    parcel = make_parcel()
    transfer_parcel = make_parcel(current_branch_id=None)
    html = (Path(__file__).parents[1] / "index.html").read_text(encoding="utf-8")
    requests = []
    errors = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("http://localhost:5173/**", lambda route: route.fulfill(
            status=200, content_type="text/html", body=html
        ))

        def backend(route):
            request = route.request
            requests.append((request.method, request.url, request.headers))
            parsed = urlsplit(request.url)
            headers = {key: value for key, value in request.headers.items()
                       if key in {"authorization", "content-type", "origin"}}
            response = client.request(
                request.method,
                parsed.path + (f"?{parsed.query}" if parsed.query else ""),
                headers=headers,
                content=request.post_data,
            )
            route.fulfill(status=response.status_code, headers=dict(response.headers),
                          body=response.content)

        page.route("http://127.0.0.1:8000/**", backend)
        page.goto("http://localhost:5173/index.html")

        def responsive_screenshot(name):
            for width in (1440, 900, 390):
                page.set_viewport_size({"width": width, "height": 1100})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (name, width)
                page.screenshot(path=str(tmp_path / f"{name}-{width}.png"), full_page=True)
            page.set_viewport_size({"width": 1440, "height": 1100})

        def login(email):
            page.locator("#login-email").fill(email)
            page.locator("#login-password").fill(TEST_PASSWORD)
            page.locator("#login-button").click()
            expect(page.locator("#account-session")).to_be_visible()

        def logout():
            page.locator("#logout-button").click()
            expect(page.locator("#login-form")).to_be_visible()

        def update_status(shipment_id, new_status):
            page.locator('#status-form [name="shipment_id"]').fill(str(shipment_id))
            page.locator('#status-form [name="new_status"]').select_option(new_status)
            page.locator("#status-button").click()
            expect(page.locator("#status-message")).to_have_text("Shipment status updated successfully")
            expect(page.locator("#status-button")).to_be_enabled()

        page.locator("#tracking-input").fill(parcel.tracking_id)
        page.locator("#track-button").click()
        expect(page.locator("#tracked-status")).to_have_text("Created")
        expect(page.locator("#tracking-history li")).to_have_count(1)
        assert all("authorization" not in headers for _, url, headers in requests if "/tracking/" in url)
        responsive_screenshot("public")

        login(manager.email)
        expect(page.locator("#parcels-body tr")).to_have_count(1)
        expect(page.locator("#admin-dashboard")).to_be_hidden()
        assert any("/api/users/me" in url for _, url, _ in requests)
        page.locator('#assign-shipment-form [name="shipment_id"]').fill(str(transfer_parcel.shipment_id))
        page.locator("#assign-shipment-button").click()
        expect(page.locator("#assign-shipment-message")).to_have_text("Shipment assigned to your branch successfully")
        expect(page.locator("#parcels-body tr")).to_have_count(2)
        responsive_screenshot("manager")
        page.reload()
        expect(page.locator("#parcels-body tr")).to_have_count(2)
        update_status(parcel.shipment_id, "PICKED_UP")
        update_status(parcel.shipment_id, "RECEIVED_AT_BRANCH")
        page.locator('#assign-driver-form [name="shipment_id"]').fill(str(parcel.shipment_id))
        page.locator('#assign-driver-form [name="driver_id"]').fill(str(driver.user_id))
        page.locator("#assign-driver-button").click()
        expect(page.locator("#assign-driver-message")).to_have_text("Driver assigned successfully")
        expect(page.locator("#parcels-body")).to_contain_text("Out for delivery")
        logout()
        expect(page.locator("#manager-dashboard")).to_be_hidden()

        login(admin.email)
        expect(page.locator("#admin-dashboard")).to_be_visible()
        page.locator('#branch-create-form [name="name"]').fill("Browser Test Hub")
        page.locator('#branch-create-form [name="location"]').fill("Abu Dhabi")
        page.locator('#branch-create-form [name="region"]').fill("Abu Dhabi")
        page.locator("#branch-create-button").click()
        expect(page.locator("#branch-create-message")).to_contain_text("Branch created successfully")
        destination_id = int(page.locator("#branch-create-message").inner_text().split(":")[-1].strip())
        page.locator('#branch-update-form [name="branch_id"]').fill(str(destination_id))
        page.locator('#branch-update-form [name="location"]').fill("Mussafah")
        page.locator("#branch-update-button").click()
        expect(page.locator("#branch-update-message")).to_have_text("Branch updated successfully")
        responsive_screenshot("admin")
        logout()

        login(manager.email)
        expect(page.locator("#parcels-body tr")).to_have_count(2)
        update_status(transfer_parcel.shipment_id, "PICKED_UP")
        page.locator('#transfer-form [name="shipment_id"]').fill(str(transfer_parcel.shipment_id))
        page.locator('#transfer-form [name="to_branch_id"]').fill(str(destination_id))
        page.locator("#transfer-button").click()
        expect(page.locator("#transfer-message")).to_have_text("Shipment transferred successfully")
        expect(page.locator("#parcels-body tr")).to_have_count(1)
        page.locator("#tracking-input").fill(parcel.tracking_id)
        page.locator("#track-button").click()
        expect(page.locator("#tracked-status")).to_have_text("Out for delivery")
        assert all("authorization" not in headers for _, url, headers in requests if "/tracking/" in url)
        logout()
        assert not errors, errors
        browser.close()
