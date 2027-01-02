"""Disabled model and unsupported IoT routes fail before external or DB effects."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from jarvis.ai.smart_environment import (
    SmartEnvironmentProvider,
    SmartEnvironmentService,
)
from jarvis.api import conversations, smart_environment
from jarvis.core.config import settings
from jarvis.core.security import Permission
from jarvis.db.models import Conversation, Message
from tests.unit.test_core_route_rbac import Adapter, client_for


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_disabled_gateway_rejected_before_message_persistence(
    monkeypatch, stream
):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "model_gateway_enabled", False)
    monkeypatch.setattr(
        conversations.gateway,
        "complete",
        AsyncMock(return_value={"response": "fixture"}),
    )
    monkeypatch.setattr(conversations.gateway, "complete_stream", MagicMock())
    engine = create_engine("sqlite://")
    Conversation.__table__.create(engine)
    Message.__table__.create(engine)
    try:
        with Session(engine) as session:
            client, user, tenant = client_for(
                monkeypatch, {Permission.DATABASE_MUTATE}, Adapter(session)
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
                assert response.status_code == 503
            assert session.execute(select(Message)).scalars().all() == []
            conversations.gateway.complete.assert_not_awaited()
            conversations.gateway.complete_stream.assert_not_called()
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["list", "get", "set"])
async def test_production_external_device_provider_denied_without_invocation(
    monkeypatch, operation
):
    monkeypatch.setattr(settings, "app_env", "production")
    provider = AsyncMock(spec=SmartEnvironmentProvider)
    service = SmartEnvironmentService(provider=provider, enabled=True)
    with pytest.raises(RuntimeError, match="not qualified"):
        if operation == "list":
            await service.list_devices()
        elif operation == "get":
            await service.get_device_state("fixture")
        else:
            await service.set_device_state("fixture", {"state": "fixture"})
    provider.list_devices.assert_not_awaited()
    provider.get_device_state.assert_not_awaited()
    provider.set_device_state.assert_not_awaited()
    monkeypatch.setattr(smart_environment, "smart_environment", service)
    with pytest.raises(HTTPException) as error:
        smart_environment._require_enabled()
    assert error.value.status_code == 503
