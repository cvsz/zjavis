"""Approval API endpoints.

Provides approval request lifecycle management with tenant isolation.
Integrates with the ApprovalService for business logic.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from jarvis.api.auth import get_current_user
from jarvis.approval import ApprovalService
from jarvis.auth import get_or_create_user_tenant, get_user_permissions, require_policy
from jarvis.core.exceptions import NotFoundError
from jarvis.core.logging import get_logger
from jarvis.core.security import Permission
from jarvis.db import get_session
from jarvis.db.models import Approval, Task

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])


class ApprovalRequest(BaseModel):
    task_id: UUID
    expires_in_minutes: int = Field(default=60, ge=1, le=10080)


class ApprovalResponse(BaseModel):
    id: str
    task_id: str
    requested_by: str
    approved_by: str | None
    state: str
    expires_at: str | None


@router.post("", response_model=ApprovalResponse, status_code=status.HTTP_201_CREATED)
async def request_approval(
    request: ApprovalRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.DEPLOYMENT_REQUEST,
            action="request approval",
            risk_level="medium",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> ApprovalResponse:
    """Request approval for a consequential action."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    result = await session.execute(
        select(Task).where(
            Task.id == request.task_id,
            Task.tenant_id == tenant.id,
            Task.user_id == user.id,
        )
    )
    if result.scalar_one_or_none() is None:
        raise NotFoundError(f"Task not found: {request.task_id}")
    service = ApprovalService(session)
    approval = await service.request_approval(
        task_id=request.task_id,
        requested_by=UUID(str(user.id)),
        expires_in_minutes=request.expires_in_minutes,
    )
    return ApprovalResponse(
        id=str(approval.id),
        task_id=str(approval.task_id),
        requested_by=str(approval.requested_by),
        approved_by=str(approval.approved_by) if approval.approved_by else None,
        state=approval.state,
        expires_at=str(approval.expires_at) if approval.expires_at else None,
    )


@router.get("", response_model=list[ApprovalResponse])
async def list_approvals(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(required_permission=Permission.READ, action="list approvals")
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
    state: str | None = None,
    limit: int = 50,
) -> list[ApprovalResponse]:
    """List approvals for the authenticated user, scoped to their tenant."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    query = (
        select(Approval)
        .join(Task, Approval.task_id == Task.id)
        .where(Task.tenant_id == tenant.id)
    )
    permissions = await get_user_permissions(session, user, tenant.id)
    if Permission.DEPLOYMENT_APPROVE not in permissions:
        query = query.where(Approval.requested_by == user.id)
    if state is not None:
        query = query.where(Approval.state == state)
    query = query.limit(limit)
    result = await session.execute(query)
    approvals = result.scalars().all()
    return [
        ApprovalResponse(
            id=str(a.id),
            task_id=str(a.task_id),
            requested_by=str(a.requested_by),
            approved_by=str(a.approved_by) if a.approved_by else None,
            state=a.state,
            expires_at=str(a.expires_at) if a.expires_at else None,
        )
        for a in approvals
    ]


@router.get("/{approval_id}", response_model=ApprovalResponse)
async def get_approval(
    approval_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(required_permission=Permission.READ, action="get approval")
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> ApprovalResponse:
    """Get a single approval by ID, scoped to the user's tenant."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    service = ApprovalService(session)
    approval = await service.get_approval(approval_id)
    # Enforce tenant isolation: the approval's task must belong to the user's tenant.
    result = await session.execute(
        select(Task).where(Task.id == approval.task_id, Task.tenant_id == tenant.id)
    )
    if result.scalar_one_or_none() is None:
        raise NotFoundError(f"Approval not found: {approval_id}")
    if approval.requested_by != user.id:
        permissions = await get_user_permissions(session, user, tenant.id)
        if Permission.DEPLOYMENT_APPROVE not in permissions:
            raise NotFoundError(f"Approval not found: {approval_id}")
    return ApprovalResponse(
        id=str(approval.id),
        task_id=str(approval.task_id),
        requested_by=str(approval.requested_by),
        approved_by=str(approval.approved_by) if approval.approved_by else None,
        state=approval.state,
        expires_at=str(approval.expires_at) if approval.expires_at else None,
    )


@router.post("/{approval_id}/grant", response_model=ApprovalResponse)
async def grant_approval(
    approval_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.DEPLOYMENT_APPROVE,
            action="grant approval",
            # This is an explicit decision, not execution of the approved action.
            risk_level="medium",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> ApprovalResponse:
    """Grant a pending approval, scoped to the user's tenant."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    service = ApprovalService(session)
    approval = await service.get_approval(approval_id)
    # Enforce tenant isolation before mutating.
    result = await session.execute(
        select(Task).where(Task.id == approval.task_id, Task.tenant_id == tenant.id)
    )
    if result.scalar_one_or_none() is None:
        raise NotFoundError(f"Approval not found: {approval_id}")
    approval = await service.grant_approval(approval_id, UUID(str(user.id)))
    return ApprovalResponse(
        id=str(approval.id),
        task_id=str(approval.task_id),
        requested_by=str(approval.requested_by),
        approved_by=str(approval.approved_by) if approval.approved_by else None,
        state=approval.state,
        expires_at=str(approval.expires_at) if approval.expires_at else None,
    )


@router.post("/{approval_id}/deny", response_model=ApprovalResponse)
async def deny_approval(
    approval_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.DEPLOYMENT_APPROVE,
            action="deny approval",
            risk_level="medium",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> ApprovalResponse:
    """Deny a pending approval, scoped to the user's tenant."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    service = ApprovalService(session)
    approval = await service.get_approval(approval_id)
    # Enforce tenant isolation before mutating.
    result = await session.execute(
        select(Task).where(Task.id == approval.task_id, Task.tenant_id == tenant.id)
    )
    if result.scalar_one_or_none() is None:
        raise NotFoundError(f"Approval not found: {approval_id}")
    approval = await service.deny_approval(approval_id, UUID(str(user.id)))
    return ApprovalResponse(
        id=str(approval.id),
        task_id=str(approval.task_id),
        requested_by=str(approval.requested_by),
        approved_by=str(approval.approved_by) if approval.approved_by else None,
        state=approval.state,
        expires_at=str(approval.expires_at) if approval.expires_at else None,
    )
