"""Approval transitions against a real disposable relational database."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from jarvis.approval import ApprovalService, task_action_digest
from jarvis.core.exceptions import AuthorizationError
from jarvis.db.models import Approval, Task


class AsyncSessionAdapter:
    """Execute SQLAlchemy ORM statements against a disposable SQLite database."""

    def __init__(self, session):
        self.session = session

    async def execute(self, statement):
        return self.session.execute(statement)

    async def commit(self):
        self.session.commit()

    async def rollback(self):
        self.session.rollback()

    async def refresh(self, value):
        self.session.refresh(value)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Task.__table__.create(engine)
    Approval.__table__.create(engine)
    yield engine
    engine.dispose()


def seed(session, *, state="pending", expires_in=60, task_id=None):
    task = session.get(Task, task_id) if task_id else None
    if task is None:
        task = Task(
            tenant_id=uuid4(),
            user_id=uuid4(),
            task_type="fixture action",
            risk_classification="high",
            state="queued",
        )
        session.add(task)
        session.flush()
    approval = Approval(
        task_id=task.id,
        requested_by=task.user_id,
        action_digest=task_action_digest(task),
        approved_by=uuid4() if state == "granted" else None,
        state=state,
        expires_at=datetime.now(UTC) + timedelta(minutes=expires_in),
    )
    session.add(approval)
    session.commit()
    return approval


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["grant_approval", "deny_approval"])
async def test_expired_pending_cannot_be_resolved(db, operation):
    with Session(db) as session:
        approval = seed(session, expires_in=-1)
        service = ApprovalService(AsyncSessionAdapter(session))
        with pytest.raises(AuthorizationError):
            await getattr(service, operation)(approval.id, uuid4())
        session.refresh(approval)
        assert approval.state == "pending"
        assert approval.approved_by is None


@pytest.mark.asyncio
async def test_stale_cached_pending_cannot_overwrite_committed_denial(db):
    with Session(db, expire_on_commit=False) as stale, Session(db) as writer:
        approval = seed(stale)
        stale_approval = stale.get(Approval, approval.id)
        assert stale_approval.state == "pending"
        service = ApprovalService(AsyncSessionAdapter(writer))
        await service.deny_approval(approval.id, uuid4())
        with pytest.raises(AuthorizationError):
            await ApprovalService(AsyncSessionAdapter(stale)).grant_approval(
                approval.id, uuid4()
            )
        writer.refresh(writer.get(Approval, approval.id))
        assert writer.get(Approval, approval.id).state == "denied"


@pytest.mark.asyncio
async def test_multiple_active_grants_do_not_crash_approval_check(db):
    with Session(db) as session:
        first = seed(session, state="granted")
        seed(session, state="granted", task_id=first.task_id)
        service = ApprovalService(AsyncSessionAdapter(session))
        assert await service.is_approved(first.task_id)
