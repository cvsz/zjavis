"""Exercise same-organization memory privacy over the actual API and database."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import anyio
from httpx import ASGITransport, AsyncClient

from jarvis.ai.memory import LocalEmbeddingFunction, serialize_embedding
from jarvis.core.security import hash_password
from jarvis.db.models import Memory, Organization, Tenant, User


async def _exercise_memory_privacy(app):
    from jarvis.db.session import async_session, init_db

    await init_db()
    unique = uuid4().hex
    async with async_session() as session:
        org = Organization(
            name=f"Synthetic memory test {unique}", slug=f"fixture-{unique}"
        )
        session.add(org)
        await session.flush()
        tenant = Tenant(
            organization_id=org.id, name="Synthetic", slug=f"fixture-{unique}"
        )
        session.add(tenant)
        await session.flush()
        names = [f"owner-{unique}", f"other-{unique}"]
        users = [
            User(
                organization_id=org.id,
                email=f"{name}@example.com",
                username=name,
                password_hash=hash_password("synthetic-test-passphrase"),
                is_active=True,
            )
            for name in names
        ]
        session.add_all(users)
        await session.flush()
        records = [
            Memory(
                tenant_id=tenant.id,
                user_id=users[0].id,
                memory_type="semantic",
                content="synthetic-owner-marker",
                embedding=serialize_embedding(
                    LocalEmbeddingFunction().embed(["synthetic-owner-marker"])[0]
                ),
            ),
            Memory(
                tenant_id=tenant.id,
                user_id=users[1].id,
                memory_type="semantic",
                content="synthetic-other-marker",
                embedding=serialize_embedding(
                    LocalEmbeddingFunction().embed(["synthetic-other-marker"])[0]
                ),
            ),
            Memory(
                tenant_id=tenant.id,
                user_id=users[0].id,
                memory_type="semantic",
                content="synthetic-expired-marker",
                expires_at=datetime.now(UTC) - timedelta(days=1),
                embedding=serialize_embedding(
                    LocalEmbeddingFunction().embed(["synthetic-expired-marker"])[0]
                ),
            ),
        ]
        session.add_all(records)
        await session.flush()
        owner_id, other_id, expired_id = [str(record.id) for record in records]
        await session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": names[0], "user_pwd": "synthetic-test-passphrase"},
        )
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        listed = await client.get("/api/v1/memory", headers=headers)
        assert listed.status_code == 200
        assert {item["id"] for item in listed.json()} == {owner_id}
        assert (
            await client.get(f"/api/v1/memory/{other_id}", headers=headers)
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/memory/{expired_id}", headers=headers)
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/memory/{owner_id}", headers=headers)
        ).status_code == 200
        result = await client.post(
            "/api/v1/memory/search",
            headers=headers,
            json={"query": "synthetic", "threshold": 0.0},
        )
        assert result.status_code == 200
        assert {item["id"] for item in result.json()} <= {owner_id}


def test_memory_privacy_across_same_tenant_users(app):
    anyio.run(_exercise_memory_privacy, app)
