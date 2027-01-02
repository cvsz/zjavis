"""Health endpoints for readiness and liveness probes.

Per javis-blueprint.md section 16.2, health and readiness probes must be
available so orchestrators can determine if the application and its
dependencies are usable.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from jarvis.core.config import settings
from jarvis.core.logging import get_logger
from jarvis.db import async_session

logger = get_logger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health", summary="Liveness probe")
async def health() -> dict[str, Any]:
    """Liveness probe: indicates the application process is alive.

    This endpoint does not check dependencies. It returns immediately
    if the process can respond.
    """
    return {"status": "alive", "service": "jarvis"}


class ReadinessProbe:
    """Share only a currently running dependency check, never cached results.

    The shared task owns its session, so cancelling an individual HTTP caller
    cannot close the database connection while another caller awaits the probe.
    """

    def __init__(
        self,
        sessions: Callable[[], AbstractAsyncContextManager[AsyncSession]],
        *,
        timeout: float = 2.0,
    ) -> None:
        self._sessions = sessions
        self._timeout = timeout
        self._inflight: asyncio.Task[bool] | None = None

    async def _check_database(self) -> bool:
        try:
            async with asyncio.timeout(self._timeout), self._sessions() as session:
                await session.execute(text("SELECT 1"))
        except Exception as exc:  # noqa: BLE001 - readiness fails closed
            logger.warning(
                "Database readiness check failed",
                extra={"error_type": type(exc).__name__},
            )
            return False
        return True

    async def check(self) -> bool:
        # No await between the test and assignment: atomic on the application
        # event loop. A finished check is never reused, even if successful.
        task = self._inflight
        if task is None or task.done():
            task = asyncio.create_task(self._check_database())
            self._inflight = task
        return await asyncio.shield(task)


async def get_readiness_probe(request: Request) -> ReadinessProbe:
    """Return the per-application probe (not shared across app instances)."""
    probe = getattr(request.app.state, "readiness_probe", None)
    if probe is None:
        probe = ReadinessProbe(async_session)
        request.app.state.readiness_probe = probe
    return cast(ReadinessProbe, probe)


@router.get("/ready", summary="Readiness probe")
async def ready(
    probe: ReadinessProbe = Depends(get_readiness_probe),  # noqa: B008
) -> dict[str, Any]:
    """Check database connectivity; fail closed on errors or timeout."""
    if not await probe.check():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "not_ready",
                "checks": {
                    "database": {
                        "status": "down",
                        "detail": "database unreachable",
                    },
                },
            },
        )
    return {
        "status": "ready",
        "service": "jarvis",
        "checks": {
            "database": {"status": "up", "detail": "SELECT 1 succeeded"},
        },
    }


@router.get("/settings", summary="Get non-sensitive application settings")
async def app_settings() -> dict[str, Any]:
    """Return non-sensitive application settings for the frontend.

    Excludes secrets (app_secret, database_url, API keys, tokens, etc.).
    Only feature flags and safe configuration values are exposed.
    """
    return {
        "app_env": settings.app_env,
        "debug": settings.debug,
        "log_level": settings.log_level,
        "host": settings.host,
        "port": settings.port,
        "voice_enabled": settings.voice_enabled,
        "vision_enabled": settings.vision_enabled,
        "agent_runtime_enabled": settings.agent_runtime_enabled,
        "smart_environment_enabled": settings.smart_environment_enabled,
        "model_gateway_enabled": settings.model_gateway_enabled,
        "cloud_fallback_enabled": settings.cloud_fallback_enabled,
        "model_gateway_budget_enabled": settings.model_gateway_budget_enabled,
        "tracing_enabled": settings.tracing_enabled,
    }
