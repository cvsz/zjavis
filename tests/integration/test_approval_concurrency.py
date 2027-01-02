"""PostgreSQL exercise of explicit approval ownership and one-time consumption."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from jarvis.approval import ApprovalService
from jarvis.core.config import settings
from jarvis.core.security import Permission, hash_password
from jarvis.db.models import (
    Organization,
    Role,
    RoleBinding,
    RolePermission,
    Task,
    Tenant,
    User,
)
from jarvis.db.models import Permission as DbPermission


@pytest.mark.asyncio
async def test_pg_approval_separation_binding_and_concurrent_consumption(
    app, monkeypatch
):
    from jarvis.db.session import async_session, init_db

    await init_db()
    unique = uuid4().hex
    monkeypatch.setattr(settings, "app_env", "production")
    async with async_session() as session:
        org = Organization(name=f"Approval fixture {unique}", slug=f"approval-{unique}")
        session.add(org)
        await session.flush()
        tenant = Tenant(
            organization_id=org.id, name=f"Fixture {unique}", slug=f"approval-{unique}"
        )
        session.add(tenant)
        await session.flush()
        names = [f"requester-{unique}", f"approver-{unique}"]
        users = [
            User(
                organization_id=org.id,
                email=f"{name}@example.com",
                username=name,
                password_hash=hash_password("synthetic-fixture-only"),
                is_active=True,
            )
            for name in names
        ]
        session.add_all(users)
        await session.flush()
        from sqlalchemy import select

        for user, grants in zip(
            users,
            (
                (Permission.DEPLOYMENT_REQUEST, Permission.TASK_REQUEST),
                (Permission.DEPLOYMENT_APPROVE,),
            ),
            strict=True,
        ):
            role = Role(
                name=f"fixture-{user.id}", description="Ephemeral explicit grant"
            )
            session.add(role)
            await session.flush()
            for name in grants:
                permission = (
                    await session.execute(
                        select(DbPermission).where(DbPermission.name == name)
                    )
                ).scalar_one_or_none()
                if permission is None:
                    permission = DbPermission(name=name)
                    session.add(permission)
                    await session.flush()
                session.add(
                    RolePermission(role_id=role.id, permission_id=permission.id)
                )
            session.add(
                RoleBinding(user_id=user.id, role_id=role.id, tenant_id=tenant.id)
            )
        await session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        tokens = []
        for name in names:
            login = await client.post(
                "/api/v1/auth/login",
                json={"username": name, "user_pwd": "synthetic-fixture-only"},
            )
            assert login.status_code == 200
            tokens.append({"Authorization": f"Bearer {login.json()['access_token']}"})
        created = await client.post(
            "/api/v1/tasks",
            headers=tokens[0],
            json={"task_type": "synthetic action", "risk_classification": "low"},
        )
        assert created.status_code == 201
        assert created.json()["risk_classification"] == "medium"
        task_id = UUID(created.json()["id"])
        req = await client.post(
            "/api/v1/approvals", headers=tokens[0], json={"task_id": str(task_id)}
        )
        assert req.status_code == 201
        approval_id = req.json()["id"]
        self_attempt = await client.post(
            f"/api/v1/approvals/{approval_id}/grant", headers=tokens[0]
        )
        assert self_attempt.status_code == 403
        result = await client.post(
            f"/api/v1/approvals/{approval_id}/grant", headers=tokens[1]
        )
        assert result.status_code == 200
        assert result.json()["state"] == "granted"

    async def consume():
        async with async_session() as session:
            target = await session.get(Task, task_id)
            assert target is not None
            return await ApprovalService(session).consume_approval(target)

    # Two real, distinct PostgreSQL sessions contend for the same task lock.
    outcomes = await asyncio.gather(consume(), consume())
    assert sorted(outcomes) == [False, True]
    assert not await consume()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        frozen = await client.put(
            f"/api/v1/tasks/{task_id}",
            headers=tokens[0],
            json={"task_type": "changed action"},
        )
        assert frozen.status_code == 403
