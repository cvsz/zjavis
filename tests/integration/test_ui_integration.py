"""Integration tests for the Phase 10 web UI and model status routes.

Drives the real FastAPI application through ASGITransport. Page routes
(/login, /dashboard) return HTML without authentication; the
/api/v1/models endpoint requires a bearer token (401 when unauthenticated).
"""

from __future__ import annotations

from typing import Any

import anyio
from httpx import ASGITransport, AsyncClient

from jarvis.api.main import create_app


async def _get(path: str, headers: dict[str, str] | None = None) -> Any:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path, headers=headers or {})


def test_login_page_returns_html() -> None:
    response = anyio.run(_get, "/login")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert "JARVIS" in response.text
    assert 'id="loginForm"' in response.text


def test_dashboard_page_returns_html() -> None:
    response = anyio.run(_get, "/dashboard")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert "System Health" in response.text
    assert "Model Status" in response.text


def test_root_redirects_to_dashboard() -> None:
    response = anyio.run(_get, "/")
    assert response.status_code in (307, 308)
    assert response.headers.get("location") == "/dashboard"


def test_models_endpoint_requires_auth() -> None:
    response = anyio.run(_get, "/api/v1/models")
    assert response.status_code == 401
