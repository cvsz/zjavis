"""Real PostgreSQL one-time refresh and independent session revocation."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from jarvis.core.security import hash_password
from jarvis.db.models import Organization, Tenant, User


@pytest.mark.asyncio
async def test_postgres_refresh_race_and_logout_family(app):
    from jarvis.db.session import async_session, init_db

    await init_db()
    unique = uuid4().hex
    username = f"rotation-{unique}"
    async with async_session() as session:
        org = Organization(name=f"Refresh fixture {unique}", slug=f"refresh-{unique}")
        session.add(org)
        await session.flush()
        session.add(
            Tenant(
                organization_id=org.id,
                name=f"Fixture {unique}",
                slug=f"refresh-{unique}",
            )
        )
        session.add(
            User(
                organization_id=org.id,
                email=f"{username}@example.com",
                username=username,
                password_hash=hash_password("synthetic-refresh-test-only"),
                is_active=True,
            )
        )
        await session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def login():
            result = await client.post(
                "/api/v1/auth/login",
                json={"username": username, "user_pwd": "synthetic-refresh-test-only"},
            )
            assert result.status_code == 200
            assert result.headers.get("cache-control") == "no-store"
            return result.json()

        pair = await login()
        unrelated = await login()
        original = pair["refresh_token"]
        # Both routes obtain sessions independently through the ASGI DB dependency.
        outcomes = await asyncio.gather(
            client.post("/api/v1/auth/refresh", json={"refresh_token": original}),
            client.post("/api/v1/auth/refresh", json={"refresh_token": original}),
        )
        assert sorted(r.status_code for r in outcomes) == [200, 401]
        winner = next(r for r in outcomes if r.status_code == 200)
        assert winner.headers.get("cache-control") == "no-store"
        rotated = winner.json()
        assert rotated["refresh_token"] != original

        def bearer(access):
            return {"Authorization": f"Bearer {access}"}

        assert (
            await client.get("/api/v1/auth/me", headers=bearer(pair["access_token"]))
        ).status_code == 401
        assert (
            await client.get("/api/v1/auth/me", headers=bearer(rotated["access_token"]))
        ).status_code == 200
        assert (
            await client.get(
                "/api/v1/auth/me", headers=bearer(unrelated["access_token"])
            )
        ).status_code == 200
        assert (
            await client.post("/api/v1/auth/refresh", json={"refresh_token": original})
        ).status_code == 401
        assert (
            await client.post(
                "/api/v1/auth/logout", headers=bearer(rotated["access_token"])
            )
        ).status_code == 204
        assert (
            await client.post(
                "/api/v1/auth/refresh", json={"refresh_token": rotated["refresh_token"]}
            )
        ).status_code == 401
        assert (
            await client.get("/api/v1/auth/me", headers=bearer(rotated["access_token"]))
        ).status_code == 401
        assert (
            await client.get(
                "/api/v1/auth/me", headers=bearer(unrelated["access_token"])
            )
        ).status_code == 200
