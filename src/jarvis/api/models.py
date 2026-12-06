"""Model API endpoints.

Provides the list of available models through the model gateway.
Requires authentication; returns 401 when unauthenticated.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from jarvis.ai.gateway import gateway
from jarvis.api.auth import get_current_user
from jarvis.core.logging import get_logger
from jarvis.db import get_session

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/models", tags=["models"])


@router.get("", response_model=list[dict[str, Any]], status_code=status.HTTP_200_OK)
async def list_models(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    authorization: str | None = None,
) -> list[dict[str, Any]]:
    """List available models from the gateway.

    Requires an authenticated user. Returns 401 when no valid bearer
    token is provided.
    """
    user = await get_current_user(session, authorization)
    _ = user  # authenticated; tenant-scoped model list can be added here
    models = [
        {
            "name": name,
            "max_context_tokens": capability.max_context_tokens,
        }
        for name, capability in gateway._models.items()
    ]
    logger.info("Models listed", extra={"user_id": str(user.id), "count": len(models)})
    return models
