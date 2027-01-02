"""Task API endpoints.

Provides CRUD operations for tasks with tenant isolation.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from jarvis.api.auth import get_current_user
from jarvis.auth import get_or_create_user_tenant, require_policy
from jarvis.core.exceptions import AuthorizationError, NotFoundError
from jarvis.core.logging import get_logger
from jarvis.core.policy import effective_task_risk
from jarvis.core.security import Permission
from jarvis.db import get_session
from jarvis.db.models import Approval, Task

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


TaskRisk = Literal["low", "medium", "high", "critical"]


class TaskCreate(BaseModel):
    task_type: str = Field(..., min_length=1, max_length=100)
    risk_classification: TaskRisk = "low"
    agent_id: UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=255)


class TaskUpdate(BaseModel):
    task_type: str | None = Field(default=None, min_length=1, max_length=100)
    risk_classification: TaskRisk | None = None
    agent_id: UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=255)


class TaskResponse(BaseModel):
    id: str
    tenant_id: str
    user_id: str
    agent_id: str | None
    task_type: str
    risk_classification: str
    state: str
    idempotency_key: str | None
    started_at: str | None
    completed_at: str | None
    retry_count: int
    error_message: str | None


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def create_task(
    request: TaskCreate,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.TASK_REQUEST,
            action="create task",
            risk_level="medium",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> TaskResponse:
    """Create a new task."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    task = Task(
        tenant_id=tenant.id,
        user_id=user.id,
        task_type=request.task_type,
        risk_classification=effective_task_risk(request.risk_classification),
        agent_id=request.agent_id,
        idempotency_key=request.idempotency_key,
    )
    session.add(task)
    try:
        await session.commit()
        await session.refresh(task)
    except Exception as exc:
        await session.rollback()
        logger.error(
            "Failed to persist task",
            extra={"task_id": str(task.id), "error": str(exc)},
        )
        raise
    logger.info("Task created", extra={"task_id": str(task.id)})
    return TaskResponse(
        id=str(task.id),
        tenant_id=str(task.tenant_id),
        user_id=str(task.user_id),
        agent_id=str(task.agent_id) if task.agent_id else None,
        task_type=task.task_type,
        risk_classification=task.risk_classification,
        state=task.state,
        idempotency_key=task.idempotency_key,
        started_at=str(task.started_at) if task.started_at else None,
        completed_at=str(task.completed_at) if task.completed_at else None,
        retry_count=task.retry_count,
        error_message=task.error_message,
    )


@router.get("", response_model=list[TaskResponse])
async def list_tasks(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(required_permission=Permission.READ, action="list tasks")
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
    state: str | None = None,
    task_type: str | None = None,
    limit: int = 50,
) -> list[TaskResponse]:
    """List tasks for the authenticated user."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    query = (
        select(Task).where(Task.user_id == user.id).where(Task.tenant_id == tenant.id)
    )
    if state is not None:
        query = query.where(Task.state == state)
    if task_type is not None:
        query = query.where(Task.task_type == task_type)
    query = query.limit(limit)
    result = await session.execute(query)
    tasks = result.scalars().all()
    return [
        TaskResponse(
            id=str(t.id),
            tenant_id=str(t.tenant_id),
            user_id=str(t.user_id),
            agent_id=str(t.agent_id) if t.agent_id else None,
            task_type=t.task_type,
            risk_classification=t.risk_classification,
            state=t.state,
            idempotency_key=t.idempotency_key,
            started_at=str(t.started_at) if t.started_at else None,
            completed_at=str(t.completed_at) if t.completed_at else None,
            retry_count=t.retry_count,
            error_message=t.error_message,
        )
        for t in tasks
    ]


@router.get("/{task_id}", response_model=TaskResponse)
async def get_task(
    task_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(required_permission=Permission.READ, action="get task")
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> TaskResponse:
    """Get a single task by ID."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    result = await session.execute(
        select(Task).where(
            Task.id == task_id, Task.user_id == user.id, Task.tenant_id == tenant.id
        )
    )
    task = result.scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"Task not found: {task_id}")
    return TaskResponse(
        id=str(task.id),
        tenant_id=str(task.tenant_id),
        user_id=str(task.user_id),
        agent_id=str(task.agent_id) if task.agent_id else None,
        task_type=task.task_type,
        risk_classification=task.risk_classification,
        state=task.state,
        idempotency_key=task.idempotency_key,
        started_at=str(task.started_at) if task.started_at else None,
        completed_at=str(task.completed_at) if task.completed_at else None,
        retry_count=task.retry_count,
        error_message=task.error_message,
    )


@router.put("/{task_id}", response_model=TaskResponse)
async def update_task(
    task_id: UUID,
    request: TaskUpdate,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.TASK_REQUEST,
            action="update task",
            risk_level="medium",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> TaskResponse:
    """Update a task."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    result = await session.execute(
        select(Task)
        .where(Task.id == task_id, Task.user_id == user.id, Task.tenant_id == tenant.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    task = result.scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"Task not found: {task_id}")

    if task.state not in ("queued", "blocked"):
        raise AuthorizationError(
            "Only queued or blocked tasks can be edited", code="invalid_task_state"
        )
    consumed = await session.execute(
        select(Approval.id)
        .where(Approval.task_id == task_id, Approval.state == "consumed")
        .limit(1)
    )
    if consumed.scalar_one_or_none() is not None:
        raise AuthorizationError(
            "Task approval already consumed; action metadata is frozen",
            code="invalid_task_state",
        )

    if request.task_type is not None:
        task.task_type = request.task_type
    task.risk_classification = effective_task_risk(
        request.risk_classification or str(task.risk_classification)
    )
    if request.agent_id is not None:
        task.agent_id = request.agent_id
    if request.idempotency_key is not None:
        task.idempotency_key = request.idempotency_key

    try:
        await session.commit()
        await session.refresh(task)
    except Exception as exc:
        await session.rollback()
        logger.error(
            "Failed to persist task update",
            extra={"task_id": str(task.id), "error": str(exc)},
        )
        raise
    logger.info("Task updated", extra={"task_id": str(task.id)})
    return TaskResponse(
        id=str(task.id),
        tenant_id=str(task.tenant_id),
        user_id=str(task.user_id),
        agent_id=str(task.agent_id) if task.agent_id else None,
        task_type=task.task_type,
        risk_classification=task.risk_classification,
        state=task.state,
        idempotency_key=task.idempotency_key,
        started_at=str(task.started_at) if task.started_at else None,
        completed_at=str(task.completed_at) if task.completed_at else None,
        retry_count=task.retry_count,
        error_message=task.error_message,
    )


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(
    task_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.DATABASE_MUTATE,
            action="delete task",
            risk_level="high",
            require_approval_on=frozenset({Permission.DATABASE_MUTATE}),
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> None:
    """Delete a task."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    result = await session.execute(
        select(Task).where(
            Task.id == task_id, Task.user_id == user.id, Task.tenant_id == tenant.id
        )
    )
    task = result.scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"Task not found: {task_id}")
    await session.delete(task)
    try:
        await session.commit()
    except Exception as exc:
        await session.rollback()
        logger.error(
            "Failed to persist task deletion",
            extra={"task_id": str(task_id), "error": str(exc)},
        )
        raise
    logger.info("Task deleted", extra={"task_id": str(task_id)})
