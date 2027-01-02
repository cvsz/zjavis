"""Readiness single-flight regression tests: no stale success, bounded failures."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from jarvis.api.health import ReadinessProbe


@pytest.mark.asyncio
async def test_concurrent_callers_share_only_inflight_probe() -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    session = AsyncMock()
    calls = 0
    closed = 0

    async def execute(_query):
        entered.set()
        await release.wait()

    session.execute.side_effect = execute

    @asynccontextmanager
    async def sessions():
        nonlocal calls, closed
        calls += 1
        try:
            yield session
        finally:
            closed += 1

    probe = ReadinessProbe(sessions)
    first = asyncio.create_task(probe.check())
    await entered.wait()
    second = asyncio.create_task(probe.check())
    await asyncio.sleep(0)
    assert calls == 1
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert await second is True
    assert closed == 1
    assert await probe.check() is True
    assert calls == closed == 2


@pytest.mark.asyncio
async def test_timeout_then_next_probe_recovers() -> None:
    blocked = asyncio.Event()
    session = AsyncMock()
    closed = 0

    async def execute(_query):
        await blocked.wait()

    session.execute.side_effect = execute

    @asynccontextmanager
    async def sessions():
        nonlocal closed
        try:
            yield session
        finally:
            closed += 1

    probe = ReadinessProbe(sessions, timeout=0.01)
    assert await probe.check() is False
    assert closed == 1
    blocked.set()
    assert await probe.check() is True
    assert closed == 2


@pytest.mark.asyncio
async def test_database_failure_not_cached_or_exposed(caplog) -> None:
    session = AsyncMock()
    session.execute.side_effect = RuntimeError("synthetic-credential-marker")

    @asynccontextmanager
    async def sessions():
        yield session

    probe = ReadinessProbe(sessions)
    assert await probe.check() is False
    assert "synthetic-credential-marker" not in caplog.text
    session.execute.side_effect = None
    assert await probe.check() is True


def test_readiness_http_503_retains_public_contract() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jarvis.api.health import get_readiness_probe, router

    session = AsyncMock()
    session.execute.side_effect = RuntimeError("synthetic-credential-marker")

    @asynccontextmanager
    async def sessions():
        yield session

    app = FastAPI()
    app.include_router(router)
    probe = ReadinessProbe(sessions)
    app.dependency_overrides[get_readiness_probe] = lambda: probe
    with TestClient(app) as client:
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {
            "detail": {
                "status": "not_ready",
                "checks": {
                    "database": {"status": "down", "detail": "database unreachable"}
                },
            }
        }
        assert "synthetic-credential-marker" not in response.text
        session.execute.side_effect = None
        assert client.get("/ready").status_code == 200
