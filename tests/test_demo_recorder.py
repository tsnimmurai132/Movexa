"""The recorder checks login availability before opening the demo."""

from importlib import import_module
from unittest.mock import MagicMock, Mock

import pytest

pytest.importorskip("playwright.sync_api")
recorder = import_module("demo_recorder")


def api_with_schema(schema):
    response = Mock(status=200)
    response.json.return_value = schema
    api = Mock()
    api.get.return_value = response
    return api, response


def test_preflight_accepts_the_actual_fastapi_login_route(client):
    schema = client.get("/openapi.json").json()
    api, response = api_with_schema(schema)
    recorder.verify_api(api)
    assert "post" in schema["paths"][recorder.LOGIN_PATH]
    assert recorder.LOGIN_PATH == "/api/auth/login"
    api.post.assert_not_called()
    response.dispose.assert_called_once()


def test_preflight_rejects_an_outdated_or_unrelated_api():
    api, response = api_with_schema({"paths": {"/auth/login": {"post": {}}}})
    with pytest.raises(RuntimeError, match="does not expose POST /api/auth/login"):
        recorder.verify_api(api)
    api.post.assert_not_called()
    response.dispose.assert_called_once()


def test_missing_api_stops_before_chromium_opens(monkeypatch):
    api = Mock()
    api.get.side_effect = recorder.PlaywrightError("Connection refused")
    playwright = MagicMock()
    playwright.request.new_context.return_value = api
    runtime = MagicMock()
    runtime.__enter__.return_value = playwright
    monkeypatch.setattr(recorder, "sync_playwright", lambda: runtime)

    with pytest.raises(RuntimeError, match="python -m uvicorn app.main:app"):
        recorder.main()
    playwright.chromium.launch.assert_not_called()
    api.dispose.assert_called_once()


def test_stopped_postgres_reports_configured_port_and_container(monkeypatch, db):
    from app.core.config import settings

    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+psycopg://user:password@localhost:5433/demo",
    )
    connect = Mock(side_effect=ConnectionRefusedError)
    monkeypatch.setattr(recorder.socket, "create_connection", connect)
    with pytest.raises(RuntimeError, match="localhost:5433.*docker start movexa-db"):
        recorder.verify_database_port()
    connect.assert_called_once_with(("localhost", 5433), timeout=3)


def test_sqlite_does_not_require_a_postgres_port(monkeypatch, db):
    from app.core.config import settings

    monkeypatch.setattr(settings, "database_url", "sqlite+pysqlite:///:memory:")
    connect = Mock()
    monkeypatch.setattr(recorder.socket, "create_connection", connect)
    recorder.verify_database_port()
    connect.assert_not_called()


def test_preflight_only_requires_the_login_operation():
    api, response = api_with_schema({"paths": {"/api/auth/login": {"post": {}}}})
    recorder.verify_api(api)
    api.post.assert_not_called()
    response.dispose.assert_called_once()
