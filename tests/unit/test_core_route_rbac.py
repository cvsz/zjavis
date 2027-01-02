"""Exercise real ASGI routing and policy decisions with synthetic roles."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from jarvis import auth
from jarvis.api import (
    agents,
    approvals,
    conversations,
    memory,
    smart_environment,
    tasks,
)
from jarvis.api.main import create_app
from jarvis.core.security import Permission
from jarvis.db import get_session
from jarvis.db.models import Conversation, Message


class Adapter:
    def __init__(self, session):
        self.session = session

    def add(self, value):
        self.session.add(value)

    async def execute(self, statement):
        return self.session.execute(statement)

    async def commit(self):
        self.session.commit()

    async def rollback(self):
        self.session.rollback()

    async def refresh(self, value):
        self.session.refresh(value)


def client_for(monkeypatch, permissions, db_session):
    user = MagicMock(id=uuid4())
    tenant = MagicMock(id=uuid4())
    monkeypatch.setattr(auth, "get_current_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        auth, "get_or_create_user_tenant", AsyncMock(return_value=tenant)
    )
    monkeypatch.setattr(
        auth, "get_user_permissions", AsyncMock(return_value=permissions)
    )
    for module in (agents, approvals, conversations, memory, smart_environment, tasks):
        monkeypatch.setattr(module, "get_current_user", AsyncMock(return_value=user))
        monkeypatch.setattr(
            module, "get_or_create_user_tenant", AsyncMock(return_value=tenant)
        )
    monkeypatch.setattr(
        approvals, "get_user_permissions", AsyncMock(return_value=permissions)
    )
    app = create_app()

    async def dependency():
        yield db_session

    app.dependency_overrides[get_session] = dependency
    return (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test"),
        user,
        tenant,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "route", ["/agents", "/approvals", "/conversations", "/memory", "/tasks"]
)
async def test_revoked_role_cannot_retrieve_protected_records(monkeypatch, route):
    session = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute.return_value = result
    client, _, _ = client_for(monkeypatch, set(), session)
    async with client:
        response = await client.get(
            "/api/v1" + route, headers={"Authorization": "Bearer fixture"}
        )
        assert response.status_code == 403
    session.execute.assert_not_called()


@pytest.mark.asyncio
async def test_read_permission_allows_own_conversation_list(monkeypatch):
    session = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute.return_value = result
    client, _, _ = client_for(monkeypatch, {Permission.READ}, session)
    async with client:
        response = await client.get(
            "/api/v1/conversations", headers={"Authorization": "Bearer fixture"}
        )
        assert response.status_code == 200
        assert response.json() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_read_only_cannot_write_chat_or_invoke_model(monkeypatch, stream):
    engine = create_engine("sqlite://")
    Conversation.__table__.create(engine)
    Message.__table__.create(engine)
    model = AsyncMock(return_value={"response": "fixture"})
    monkeypatch.setattr(conversations.gateway, "complete", model)
    stream_model = MagicMock()
    monkeypatch.setattr(conversations.gateway, "complete_stream", stream_model)
    try:
        with Session(engine) as session:
            client, user, tenant = client_for(
                monkeypatch, {Permission.READ}, Adapter(session)
            )
            conversation = Conversation(user_id=user.id, tenant_id=tenant.id)
            session.add(conversation)
            session.commit()
            suffix = "/chat/stream" if stream else "/chat"
            async with client:
                response = await client.post(
                    f"/api/v1/conversations/{conversation.id}{suffix}",
                    headers={"Authorization": "Bearer fixture"},
                    json={"message": "fixture message"},
                )
                assert response.status_code == 403
            assert session.execute(select(Message)).scalars().all() == []
            model.assert_not_awaited()
            stream_model.assert_not_called()
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_explicit_mutation_permission_allows_chat_preserving_ownership(
    monkeypatch,
):
    engine = create_engine("sqlite://")
    Conversation.__table__.create(engine)
    Message.__table__.create(engine)
    model = AsyncMock(
        return_value={"response": "fixture", "usage": {"total_tokens": 2}}
    )
    monkeypatch.setattr(conversations.gateway, "complete", model)
    try:
        with Session(engine) as session:
            client, user, tenant = client_for(
                monkeypatch, {Permission.DATABASE_MUTATE}, Adapter(session)
            )
            conversation = Conversation(user_id=user.id, tenant_id=tenant.id)
            session.add(conversation)
            session.commit()
            async with client:
                response = await client.post(
                    f"/api/v1/conversations/{conversation.id}/chat",
                    headers={"Authorization": "Bearer fixture"},
                    json={"message": "fixture message"},
                )
                assert response.status_code == 200
                assert response.json()["response"] == "fixture"
            assert len(session.execute(select(Message)).scalars().all()) == 2
            model.assert_awaited_once()
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind",
    [
        "agent",
        "approval",
        "conversation",
        "memory",
        "task",
        "conversation-search",
        "semantic-search",
    ],
)
async def test_revoked_role_cannot_retrieve_details_or_search(monkeypatch, kind):
    ident = str(uuid4())
    paths = {
        "agent": f"/agents/{ident}",
        "approval": f"/approvals/{ident}",
        "conversation": f"/conversations/{ident}",
        "memory": f"/memory/{ident}",
        "task": f"/tasks/{ident}",
        "conversation-search": f"/memory/{ident}/search?query=fixture",
        "semantic-search": "/memory/search",
    }
    session = AsyncMock()
    client, _, _ = client_for(monkeypatch, set(), session)
    async with client:
        if kind == "semantic-search":
            response = await client.post(
                "/api/v1" + paths[kind],
                json={"query": "fixture"},
                headers={"Authorization": "Bearer fixture"},
            )
        else:
            response = await client.get(
                "/api/v1" + paths[kind], headers={"Authorization": "Bearer fixture"}
            )
        assert response.status_code == 403
    session.execute.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["conversation", "message"])
async def test_read_only_cannot_create_conversation_or_message(monkeypatch, route):
    session = AsyncMock()
    client, _, _ = client_for(monkeypatch, {Permission.READ}, session)
    async with client:
        path = "/api/v1/conversations"
        request = {"title": "fixture"}
        if route == "message":
            path += f"/{uuid4()}/messages"
            request = {"role": "user", "content": "fixture"}
        response = await client.post(
            path, json=request, headers={"Authorization": "Bearer fixture"}
        )
        assert response.status_code == 403
    session.add.assert_not_called()
    session.commit.assert_not_awaited()
