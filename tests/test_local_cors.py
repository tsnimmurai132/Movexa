"""Browser access for the local frontend without admitting unrelated origins."""

import pytest


@pytest.mark.parametrize(
    "origin",
    [
        "null",  # Origin sent by a file:// page.
        "http://localhost",
        "http://localhost:3000",
        "http://127.0.0.1",
        "http://127.0.0.1:5500",
    ],
)
def test_local_frontend_can_preflight_json_and_bearer_requests(client, origin):
    response = client.options(
        "/api/auth/login",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,authorization",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "authorization" in response.headers["access-control-allow-headers"].lower()


@pytest.mark.parametrize(
    "origin", ["https://example.com", "http://localhost.example.com:3000"]
)
def test_unrelated_frontend_origin_is_rejected(client, origin):
    response = client.options(
        "/api/auth/login",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_file_frontend_can_read_authentication_errors(client):
    response = client.post(
        "/api/auth/login",
        json={"email": "missing@example.com", "password": "wrong-password"},
        headers={"Origin": "null"},
    )
    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == "null"
    assert response.json()["detail"] == "Incorrect email or password"
