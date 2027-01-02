"""Binding, separation of duties, and consumption using disposable SQL rows."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from jarvis.approval import ApprovalService
from jarvis.core.exceptions import AuthorizationError
from jarvis.db.models import Approval, Task
from tests.unit.test_approval_lifecycle import AsyncSessionAdapter


class Adapter(AsyncSessionAdapter):
    def add(self, value):
        self.session.add(value)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Task.__table__.create(engine)
    Approval.__table__.create(engine)
    yield engine
    engine.dispose()


def task_fixture(session):
    task = Task(
        tenant_id=uuid4(),
        user_id=uuid4(),
        task_type="synthetic action",
        risk_classification="high",
        state="queued",
    )
    session.add(task)
    session.commit()
    return task


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["grant_approval", "deny_approval"])
async def test_requester_cannot_decide_own_approval(db, decision):
    with Session(db) as session:
        task = task_fixture(session)
        service = ApprovalService(Adapter(session))
        approval = await service.request_approval(
            task_id=task.id, requested_by=task.user_id
        )
        with pytest.raises(AuthorizationError):
            await getattr(service, decision)(approval.id, task.user_id)
        session.refresh(approval)
        assert approval.state == "pending"


@pytest.mark.asyncio
async def test_grant_does_not_authorize_changed_task(db):
    with Session(db) as session:
        task = task_fixture(session)
        service = ApprovalService(Adapter(session))
        approval = await service.request_approval(
            task_id=task.id, requested_by=task.user_id
        )
        await service.grant_approval(approval.id, uuid4())
        assert await service.is_approved(task.id)
        task.task_type = "different action"
        session.commit()
        assert not await service.is_approved(task.id)


@pytest.mark.asyncio
async def test_legacy_unbound_grant_rejected(db):
    with Session(db) as session:
        task = task_fixture(session)
        session.add(
            Approval(
                task_id=task.id,
                requested_by=task.user_id,
                approved_by=uuid4(),
                state="granted",
                expires_at=datetime.now(UTC) + timedelta(minutes=60),
            )
        )
        session.commit()
        assert not await ApprovalService(Adapter(session)).is_approved(task.id)


@pytest.mark.asyncio
async def test_binding_consumed_once_even_with_duplicate_grants(db):
    with Session(db) as session:
        task = task_fixture(session)
        service = ApprovalService(Adapter(session))
        for _ in range(2):
            approval = await service.request_approval(
                task_id=task.id, requested_by=task.user_id
            )
            await service.grant_approval(approval.id, uuid4())
        assert await service.consume_approval(task)
        assert not await service.consume_approval(task)
        assert not await service.is_approved(task.id)


@pytest.mark.asyncio
@pytest.mark.parametrize("route_name", ["grant_approval", "deny_approval"])
async def test_decision_route_requires_approver_not_requester_permission(
    monkeypatch, route_name
):
    from inspect import signature
    from unittest.mock import AsyncMock, MagicMock

    from jarvis import auth
    from jarvis.api import approvals
    from jarvis.core.security import Permission

    user = MagicMock()
    user.id = uuid4()
    tenant = MagicMock()
    tenant.id = uuid4()
    monkeypatch.setattr(auth, "get_current_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        auth, "get_or_create_user_tenant", AsyncMock(return_value=tenant)
    )
    decision = (
        signature(getattr(approvals, route_name)).parameters["_"].default.dependency
    )
    monkeypatch.setattr(
        auth,
        "get_user_permissions",
        AsyncMock(return_value={Permission.DEPLOYMENT_REQUEST}),
    )
    with pytest.raises(AuthorizationError):
        await decision(session=MagicMock(), authorization="Bearer fixture")
    monkeypatch.setattr(
        auth,
        "get_user_permissions",
        AsyncMock(return_value={Permission.DEPLOYMENT_APPROVE}),
    )
    assert await decision(session=MagicMock(), authorization="Bearer fixture") is user
