"""Regression coverage for session, tenant, and request admission boundaries."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from pydantic import ValidationError
from starlette.testclient import TestClient

from jarvis.ai.agent_runtime import AgentRuntime
from jarvis.api import approvals, main
from jarvis.api.tasks import TaskCreate, TaskUpdate
from jarvis.core.exceptions import AuthorizationError, NotFoundError
from jarvis.core.security import create_access_token
from jarvis.db.models import Agent, Task


def test_same_second_session_tokens_are_distinct() -> None:
    """Two successful logins must not create duplicate token hashes."""
    with patch("jarvis.core.security.datetime") as clock:
        clock.now.return_value = datetime(2027, 1, 1, tzinfo=UTC)
        first = create_access_token("same-user")
        second = create_access_token("same-user")
    assert first != second


@pytest.mark.parametrize("risk", ["unknown", "HIGH", ""])
def test_invalid_task_risk_is_rejected(risk: str) -> None:
    """Only declared risk classifications may cross the API boundary."""
    with pytest.raises(ValidationError):
        TaskCreate(task_type="test", risk_classification=risk)
    with pytest.raises(ValidationError):
        TaskUpdate(risk_classification=risk)


@pytest.mark.asyncio
@pytest.mark.parametrize("risk", ["critical", "unknown", "HIGH"])
async def test_runtime_requires_approval_for_non_low_risk(risk: str) -> None:
    """Legacy or malformed stored risk must never make a task low-risk."""
    runtime = AgentRuntime(session=AsyncMock(), enabled=True)
    assert await runtime._requires_approval(Task(risk_classification=risk))


@pytest.mark.asyncio
async def test_runtime_rejects_foreign_tenant_agent() -> None:
    """A scoped task must not use an agent belonging to another tenant."""
    task = Task(
        id=uuid4(),
        tenant_id=uuid4(),
        user_id=uuid4(),
        agent_id=uuid4(),
        task_type="test",
        state="queued",
        risk_classification="low",
    )
    agent = Agent(id=task.agent_id, tenant_id=uuid4(), is_active=True)
    session = AsyncMock()
    task_result, agent_result = MagicMock(), MagicMock()
    task_result.scalar_one_or_none.return_value = task
    agent_result.scalar_one_or_none.return_value = agent
    session.execute.side_effect = [task_result, agent_result]
    with patch("jarvis.ai.agent_runtime.OrchestrationEngine") as engine:
        engine.return_value.execute = AsyncMock(return_value={"state": "completed"})
        with pytest.raises(AuthorizationError):
            await AgentRuntime(session=session, enabled=True).execute_task(
                task.id, tenant_id=task.tenant_id, user_id=task.user_id
            )


@pytest.mark.asyncio
async def test_approval_request_rejects_missing_or_out_of_scope_task() -> None:
    """A nonexistent/foreign task must not be written into the approval table."""
    session = AsyncMock()
    session.add = MagicMock()
    session.execute.return_value.scalar_one_or_none = MagicMock(return_value=None)
    user = MagicMock(id=uuid4())
    tenant = MagicMock(id=uuid4())
    with (
        patch.object(approvals, "get_current_user", new=AsyncMock(return_value=user)),
        patch.object(
            approvals,
            "get_or_create_user_tenant",
            new=AsyncMock(return_value=tenant),
        ),
        pytest.raises(NotFoundError),
    ):
        await approvals.request_approval(
            approvals.ApprovalRequest(task_id=uuid4()),
            session=session,
            _=None,
            authorization="Bearer synthetic",
        )
    session.add.assert_not_called()


def test_untrusted_forwarded_ip_cannot_choose_rate_limit_bucket() -> None:
    """Changing a client header must not change the peer's rate-limit identity."""
    main._RATE_LIMIT_STORE.clear()
    try:
        with TestClient(main.create_app()) as client:
            for index in range(main._RATE_LIMIT_MAX_REQUESTS):
                response = client.get(
                    "/settings", headers={"X-Forwarded-For": f"192.0.2.{index}"}
                )
                assert response.status_code == 200
            response = client.get(
                "/settings", headers={"X-Forwarded-For": "198.51.100.1"}
            )
            assert response.status_code == 429
    finally:
        main._RATE_LIMIT_STORE.clear()


def test_unmatched_paths_do_not_become_metric_labels() -> None:
    """Unknown request paths must map to a bounded label, not raw user data."""
    from jarvis.core.metrics import get_metrics

    main._RATE_LIMIT_STORE.clear()
    try:
        with TestClient(main.create_app()) as client:
            assert (
                client.get("/unmatched-production-regression-marker").status_code == 404
            )
        metrics = get_metrics().decode()
        assert "unmatched-production-regression-marker" not in metrics
    finally:
        main._RATE_LIMIT_STORE.clear()


def test_rate_limit_store_has_a_hard_client_capacity() -> None:
    """A large number of distinct peers must not grow the process indefinitely."""
    main._RATE_LIMIT_STORE.clear()
    try:
        with patch.object(main, "_RATE_LIMIT_MAX_CLIENTS", 2, create=True):
            assert main._check_rate_limit("192.0.2.1")
            assert main._check_rate_limit("192.0.2.2")
            assert not main._check_rate_limit("192.0.2.3")
        assert len(main._RATE_LIMIT_STORE) == 2
    finally:
        main._RATE_LIMIT_STORE.clear()


def test_parameterized_routes_use_template_in_metrics() -> None:
    """Resource identifiers must not create one time series per object."""
    from jarvis.core.metrics import get_metrics

    main._RATE_LIMIT_STORE.clear()
    identifier = uuid4()
    try:
        with TestClient(main.create_app()) as client:
            assert client.get(f"/api/v1/tasks/{identifier}").status_code == 401
        metrics = get_metrics().decode()
        assert str(identifier) not in metrics
        assert 'endpoint="/api/v1/tasks/{task_id}"' in metrics
    finally:
        main._RATE_LIMIT_STORE.clear()


@pytest.mark.parametrize("chunk_size,overlap", [(100, 100), (100, 101)])
def test_ingest_rejects_nonadvancing_chunks(chunk_size: int, overlap: int) -> None:
    from jarvis.api.memory import IngestRequest

    with pytest.raises(ValidationError):
        IngestRequest(
            content="synthetic document",
            source="test",
            chunk_size=chunk_size,
            overlap=overlap,
        )


@pytest.mark.asyncio
async def test_conversation_memory_search_checks_ownership() -> None:
    from jarvis.api import memory

    session = AsyncMock()
    session.execute.return_value.scalar_one_or_none = MagicMock(return_value=None)
    user, tenant = MagicMock(id=uuid4()), MagicMock(id=uuid4())
    with (
        patch.object(memory, "get_current_user", new=AsyncMock(return_value=user)),
        patch.object(
            memory, "get_or_create_user_tenant", new=AsyncMock(return_value=tenant)
        ),
        patch.object(memory, "MemoryService") as service,
        pytest.raises(NotFoundError),
    ):
        await memory.search_memory(
            uuid4(), "test", session=session, authorization="Bearer synthetic"
        )
    service.assert_not_called()


@pytest.mark.asyncio
async def test_conversation_search_passes_exact_user_and_source_scope() -> None:
    from jarvis.api import memory

    session = AsyncMock()
    session.execute.return_value.scalar_one_or_none = MagicMock(return_value=object())
    user, tenant = MagicMock(id=uuid4()), MagicMock(id=uuid4())
    conversation_id = uuid4()
    with (
        patch.object(memory, "get_current_user", new=AsyncMock(return_value=user)),
        patch.object(
            memory, "get_or_create_user_tenant", new=AsyncMock(return_value=tenant)
        ),
        patch.object(memory, "MemoryService") as service,
    ):
        service.return_value.search_memories = AsyncMock(return_value=[])
        assert (
            await memory.search_memory(
                conversation_id,
                "test",
                session=session,
                authorization="Bearer synthetic",
            )
            == []
        )
        service.return_value.search_memories.assert_awaited_once_with(
            tenant_id=str(tenant.id),
            user_id=str(user.id),
            source_type="conversation",
            source_id=str(conversation_id),
            memory_type="conversation",
            query="test",
            limit=10,
        )


@pytest.mark.parametrize("chunk_size,overlap", [(0, 0), (100, -1), (100, 100)])
def test_chunk_helper_rejects_invalid_progress(chunk_size: int, overlap: int) -> None:
    from jarvis.ai.memory import chunk_text

    with pytest.raises(ValueError):
        chunk_text("test", chunk_size=chunk_size, overlap=overlap)


@pytest.mark.asyncio
async def test_memory_service_query_enforces_source_and_user_scope() -> None:
    from jarvis.ai.memory import MemoryService

    session = AsyncMock()
    session.execute.return_value.scalars = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = []
    await MemoryService(session).search_memories(
        tenant_id=str(uuid4()),
        user_id=str(uuid4()),
        source_type="conversation",
        source_id=str(uuid4()),
    )
    statement = str(session.execute.await_args.args[0])
    for name in ("user_id", "source_type", "source_id"):
        assert f"memories.{name} =" in statement


def test_advisory_audit_workflows_do_not_consume_signing_or_reviewer_secrets() -> None:
    from pathlib import Path

    workflows = Path(__file__).resolve().parents[2] / ".github/workflows"
    for name in ("auto-fix-open-prs.yml", "automated-audit-review-approve.yml"):
        content = (workflows / name).read_text()
        assert "secrets.POLIEDBC_PAT" not in content
        assert "secrets.GPG_SIGNING_KEY" not in content
        assert "pull-requests: write" not in content
        assert "commit.gpgsign false" not in content


def test_template_sync_never_creates_unsigned_commits() -> None:
    from pathlib import Path

    text = (
        Path(__file__).resolve().parents[2] / ".github/workflows/template-sync.yml"
    ).read_text()
    assert "git commit " not in text
    assert "git push " not in text
    assert "contents: write" not in text
    assert "scripts/sync_template.py --dry-run" in text
