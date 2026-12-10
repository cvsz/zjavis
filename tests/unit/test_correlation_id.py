"""Unit tests for request correlation ID middleware.

Verifies that every response carries an ``X-Request-ID`` header and that a
client-supplied ID is echoed back for end-to-end request traceability.
"""

from __future__ import annotations

from starlette.testclient import TestClient

from jarvis.api.main import create_app


def test_response_echoes_client_request_id() -> None:
    """A client-supplied X-Request-ID must be echoed on the response."""
    app = create_app()
    client = TestClient(app)
    client_id = "test-correlation-id-12345"
    response = client.get("/health", headers={"X-Request-ID": client_id})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == client_id


def test_response_generates_request_id_when_absent() -> None:
    """When no X-Request-ID is supplied, the server must generate one."""
    app = create_app()
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    request_id = response.headers["X-Request-ID"]
    assert request_id
    # Generated IDs must be non-empty and look like a UUID hex string.
    assert len(request_id) == 32
    int(request_id, 16)  # raises ValueError if not valid hex


def test_health_still_alive_with_correlation_id() -> None:
    """Adding correlation ID must not change existing /health behavior."""
    app = create_app()
    client = TestClient(app)
    response = client.get("/health", headers={"X-Request-ID": "abc"})
    assert response.status_code == 200
    assert response.json()["status"] == "alive"
