"""Regression coverage for live dashboard route and disabled feature failures."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from jarvis.api import smart_environment as api

ASSETS = Path(__file__).resolve().parents[2] / "src/jarvis/ui/assets"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["list", "get", "set"])
async def test_disabled_smart_environment_is_explicit(monkeypatch, operation):
    monkeypatch.setattr(api, "get_current_user", AsyncMock())
    monkeypatch.setattr(api.smart_environment, "enabled", False)
    with pytest.raises(HTTPException) as error:
        if operation == "list":
            await api.list_devices(session=AsyncMock(), authorization="Bearer fixture")
        elif operation == "get":
            await api.get_device_state(
                "fixture", session=AsyncMock(), authorization="Bearer fixture"
            )
        else:
            await api.set_device_state(
                "fixture",
                api.DeviceStateRequest(state={"fixture": "value"}),
                session=AsyncMock(),
                _=None,
                authorization="Bearer fixture",
            )
    assert error.value.status_code == 503


def test_dashboard_settings_uses_root_route():
    js = (ASSETS / "dashboard.js").read_text()
    assert "json('/settings')" not in js
    assert "fetch('/settings')" in js
    assert "Smart environment disabled" in js


def test_dashboard_tables_fit_grid_and_have_valid_state_cells():
    css = (ASSETS / "dashboard.css").read_text()
    js = (ASSETS / "dashboard.js").read_text()
    assert "overflow-x: auto" in css
    assert "<td>${badge(t.state)}</td>" in js
    assert "<td>${badge(a.state)}</td>" in js
