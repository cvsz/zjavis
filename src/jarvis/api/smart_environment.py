"""Smart Environment API endpoints.

Provides IoT device management operations.
Gated behind the smart_environment_enabled configuration flag.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from jarvis.ai.smart_environment import smart_environment
from jarvis.api.auth import get_current_user
from jarvis.auth import get_or_create_user_tenant, require_policy
from jarvis.core.logging import get_logger
from jarvis.core.security import Permission
from jarvis.db import get_session

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/smart-environment", tags=["smart-environment"])


def _require_enabled() -> None:
    """Return an explicit unavailable response for a disabled feature."""
    try:
        smart_environment.require_enabled()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


class DeviceStateRequest(BaseModel):
    state: dict[str, str]


class DeviceListResponse(BaseModel):
    devices: list[dict[str, object]]


class DeviceStateResponse(BaseModel):
    device_id: str
    state: dict[str, object]


@router.get("/devices", response_model=DeviceListResponse)
async def list_devices(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(required_permission=Permission.READ, action="list devices")
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> DeviceListResponse:
    """List all available smart environment devices."""
    await get_current_user(session, authorization)
    _require_enabled()
    devices = await smart_environment.list_devices()
    return DeviceListResponse(devices=devices)


@router.get("/devices/{device_id}/state", response_model=DeviceStateResponse)
async def get_device_state(
    device_id: str,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(required_permission=Permission.READ, action="get device state")
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> DeviceStateResponse:
    """Get the current state of a device."""
    await get_current_user(session, authorization)
    _require_enabled()
    result = await smart_environment.get_device_state(device_id)
    if "error" in result:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=result["error"]
        )
    return DeviceStateResponse(
        device_id=result.get("device_id", device_id),
        state=result.get("state", {}),
    )


@router.post("/devices/{device_id}/state", response_model=DeviceStateResponse)
async def set_device_state(
    device_id: str,
    request: DeviceStateRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.DATABASE_MUTATE,
            action="set device state",
            risk_level="medium",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> DeviceStateResponse:
    """Set the state of a device."""
    user = await get_current_user(session, authorization)
    _require_enabled()
    # Ensure a tenant record exists for the user (tenant isolation side effect).
    await get_or_create_user_tenant(session, user)
    result = await smart_environment.set_device_state(device_id, request.state)
    if "error" in result:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=result["error"]
        )
    return DeviceStateResponse(
        device_id=result.get("device_id", device_id),
        state=result.get("state", {}),
    )
