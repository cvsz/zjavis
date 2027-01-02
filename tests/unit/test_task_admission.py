"""Task metadata admission and conservative deployment risk policy."""

from inspect import signature
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from jarvis import auth
from jarvis.ai.agent_runtime import AgentRuntime
from jarvis.api import tasks
from jarvis.core.config import settings
from jarvis.core.exceptions import AuthorizationError
from jarvis.db.models import Approval, Task
from tests.unit.test_approval_binding import Adapter, task_fixture


@pytest.mark.asyncio
@pytest.mark.parametrize("route_name", ["create_task", "update_task"])
async def test_metadata_permission_is_not_recursive_execution_approval(
    monkeypatch, route_name
):
    user = MagicMock()
    user.id = uuid4()
    tenant = MagicMock()
    tenant.id = uuid4()
    monkeypatch.setattr(auth, "get_current_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        auth, "get_or_create_user_tenant", AsyncMock(return_value=tenant)
    )
    monkeypatch.setattr(
        auth, "get_user_permissions", AsyncMock(return_value={"task.request"})
    )
    dependency = (
        signature(getattr(tasks, route_name)).parameters["_"].default.dependency
    )
    assert await dependency(session=MagicMock(), authorization="Bearer fixture") is user


@pytest.mark.asyncio
async def test_prod_legacy_low_task_requires_approval(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    task = Task(task_type="unclassified", risk_classification="low")
    assert await AgentRuntime(session=MagicMock())._requires_approval(task)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Task.__table__.create(engine)
    Approval.__table__.create(engine)
    yield engine
    engine.dispose()


@pytest.mark.asyncio
async def test_prod_create_defaults_to_approval_required_risk(monkeypatch, db):
    monkeypatch.setattr(settings, "app_env", "production")
    user = MagicMock()
    user.id = uuid4()
    tenant = MagicMock()
    tenant.id = uuid4()
    monkeypatch.setattr(tasks, "get_current_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        tasks, "get_or_create_user_tenant", AsyncMock(return_value=tenant)
    )
    with Session(db) as session:
        created = await tasks.create_task(
            tasks.TaskCreate(task_type="unclassified"),
            session=Adapter(session),
            authorization="Bearer fixture",
            _=None,
        )
        assert created.risk_classification == "medium"
        assert created.state == "queued"


@pytest.mark.asyncio
async def test_task_metadata_update_rejects_running_task(monkeypatch, db):
    with Session(db) as session:
        task = task_fixture(session)
        task.state = "running"
        session.commit()
        user = MagicMock()
        user.id = task.user_id
        tenant = MagicMock()
        tenant.id = task.tenant_id
        monkeypatch.setattr(tasks, "get_current_user", AsyncMock(return_value=user))
        monkeypatch.setattr(
            tasks, "get_or_create_user_tenant", AsyncMock(return_value=tenant)
        )
        with pytest.raises(AuthorizationError):
            await tasks.update_task(
                task.id,
                tasks.TaskUpdate(task_type="different"),
                session=Adapter(session),
                authorization="Bearer fixture",
                _=None,
            )
        session.refresh(task)
        assert task.task_type == "synthetic action"


@pytest.mark.asyncio
async def test_prod_metadata_edit_raises_risk_floor_and_invalidates_grant(
    monkeypatch, db
):
    monkeypatch.setattr(settings, "app_env", "production")
    from jarvis.approval import ApprovalService

    with Session(db) as session:
        task = task_fixture(session)
        service = ApprovalService(Adapter(session))
        approval = await service.request_approval(
            task_id=task.id, requested_by=task.user_id
        )
        await service.grant_approval(approval.id, uuid4())
        user = MagicMock()
        user.id = task.user_id
        tenant = MagicMock()
        tenant.id = task.tenant_id
        monkeypatch.setattr(tasks, "get_current_user", AsyncMock(return_value=user))
        monkeypatch.setattr(
            tasks, "get_or_create_user_tenant", AsyncMock(return_value=tenant)
        )
        updated = await tasks.update_task(
            task.id,
            tasks.TaskUpdate(task_type="changed", risk_classification="low"),
            session=Adapter(session),
            authorization="Bearer fixture",
            _=None,
        )
        assert updated.risk_classification == "medium"
        assert not await service.is_approved(task.id)


@pytest.mark.asyncio
async def test_consumed_action_metadata_cannot_be_changed_before_execution(
    monkeypatch, db
):
    from jarvis.approval import ApprovalService

    with Session(db) as session:
        task = task_fixture(session)
        service = ApprovalService(Adapter(session))
        approval = await service.request_approval(
            task_id=task.id, requested_by=task.user_id
        )
        await service.grant_approval(approval.id, uuid4())
        assert await service.consume_approval(task)
        user = MagicMock()
        user.id = task.user_id
        tenant = MagicMock()
        tenant.id = task.tenant_id
        monkeypatch.setattr(tasks, "get_current_user", AsyncMock(return_value=user))
        monkeypatch.setattr(
            tasks, "get_or_create_user_tenant", AsyncMock(return_value=tenant)
        )
        with pytest.raises(AuthorizationError):
            await tasks.update_task(
                task.id,
                tasks.TaskUpdate(task_type="different"),
                session=Adapter(session),
                authorization="Bearer fixture",
                _=None,
            )
        session.refresh(task)
        assert task.task_type == "synthetic action"
