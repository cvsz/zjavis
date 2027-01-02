"""Approval service: manages pending approvals for consequential actions.

Per javis-blueprint.md section 15.3, consequential actions require
explicit operator approval at execution time. Approvals are persisted
and have a lifecycle: pending -> granted/denied/expired.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from jarvis.core.exceptions import AuthorizationError, NotFoundError
from jarvis.core.logging import get_logger
from jarvis.db.models import Approval, Task

logger = get_logger(__name__)


def task_action_digest(task: Task) -> str:
    """Versioned binding to the persisted action-defining task fields."""
    payload = {
        "version": 1,
        "task_id": str(task.id),
        "tenant_id": str(task.tenant_id),
        "user_id": str(task.user_id),
        "agent_id": str(task.agent_id) if task.agent_id is not None else None,
        "task_type": str(task.task_type),
        "risk_classification": str(task.risk_classification),
        "idempotency_key": task.idempotency_key,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


class ApprovalService:
    """Creates, retrieves, and resolves approval requests."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def request_approval(
        self,
        *,
        task_id: UUID,
        requested_by: UUID,
        expires_in_minutes: int = 60,
    ) -> Approval:
        """Create a pending approval request.

        Args:
            task_id: The task requiring approval.
            requested_by: The user requesting the approval.
            expires_in_minutes: Minutes until the approval expires.

        Returns:
            The created :class:`Approval` record.
        """
        task = await self._locked_task(task_id)
        if task is None or task.user_id != requested_by:
            raise NotFoundError(f"Task not found: {task_id}")
        if task.state not in ("queued", "blocked"):
            raise AuthorizationError(
                "Task is not eligible for approval", code="invalid_approval_state"
            )
        digest = task_action_digest(task)
        if await self._was_consumed(task_id, digest):
            raise AuthorizationError(
                "Task action approval already consumed", code="invalid_approval_state"
            )
        expires_at = datetime.now(UTC) + timedelta(minutes=expires_in_minutes)
        approval = Approval(
            task_id=task_id,
            requested_by=requested_by,
            state="pending",
            expires_at=expires_at,
            action_digest=digest,
        )
        self.session.add(approval)
        try:
            await self.session.commit()
            await self.session.refresh(approval)
        except Exception as exc:
            await self.session.rollback()
            logger.error(
                "Failed to persist approval request",
                extra={
                    "task_id": str(task_id),
                    "error": str(exc),
                },
            )
            raise
        logger.info(
            "Approval requested",
            extra={
                "approval_id": str(approval.id),
                "task_id": str(task_id),
                "requested_by": str(requested_by),
                "expires_at": expires_at.isoformat(),
            },
        )
        return approval

    async def get_approval(self, approval_id: UUID) -> Approval:
        """Retrieve an approval by ID.

        Raises:
            NotFoundError: If the approval does not exist.
        """
        result = await self.session.execute(
            select(Approval).where(Approval.id == approval_id)
        )
        approval = result.scalar_one_or_none()
        if approval is None:
            raise NotFoundError(f"Approval not found: {approval_id}")
        return approval

    async def grant_approval(self, approval_id: UUID, approved_by: UUID) -> Approval:
        """Grant a pending approval.

        Args:
            approval_id: The approval to grant.
            approved_by: The user granting the approval.

        Returns:
            The updated :class:`Approval`.

        Raises:
            NotFoundError: If the approval does not exist.
            AuthorizationError: If the approval is not in pending state.
        """
        approval = await self._resolve_pending(approval_id, approved_by, "granted")
        try:
            await self.session.commit()
            await self.session.refresh(approval)
        except Exception as exc:
            await self.session.rollback()
            logger.error(
                "Failed to persist approval grant",
                extra={
                    "approval_id": str(approval_id),
                    "error": str(exc),
                },
            )
            raise
        logger.info(
            "Approval granted",
            extra={
                "approval_id": str(approval_id),
                "approved_by": str(approved_by),
            },
        )
        return approval

    async def deny_approval(self, approval_id: UUID, approved_by: UUID) -> Approval:
        """Deny a pending approval.

        Args:
            approval_id: The approval to deny.
            approved_by: The user denying the approval.

        Returns:
            The updated :class:`Approval`.
        """
        approval = await self._resolve_pending(approval_id, approved_by, "denied")
        try:
            await self.session.commit()
            await self.session.refresh(approval)
        except Exception as exc:
            await self.session.rollback()
            logger.error(
                "Failed to persist approval denial",
                extra={
                    "approval_id": str(approval_id),
                    "error": str(exc),
                },
            )
            raise
        logger.info(
            "Approval denied",
            extra={
                "approval_id": str(approval_id),
                "approved_by": str(approved_by),
            },
        )
        return approval

    async def _resolve_pending(
        self, approval_id: UUID, approved_by: UUID, state: str
    ) -> Approval:
        """Atomically resolve a live pending approval, never a stale ORM snapshot."""
        existing = await self.get_approval(approval_id)
        task = await self._locked_task(existing.task_id)
        if task is None or task.state not in ("queued", "blocked"):
            raise AuthorizationError(
                "Task is not eligible for approval", code="invalid_approval_state"
            )
        digest = task_action_digest(task)
        if await self._was_consumed(task.id, digest):
            raise AuthorizationError(
                "Task action approval already consumed", code="invalid_approval_state"
            )
        result = await self.session.execute(
            update(Approval)
            .where(
                Approval.id == approval_id,
                Approval.state == "pending",
                Approval.expires_at > datetime.now(UTC),
                Approval.requested_by != approved_by,
                Approval.requested_by == task.user_id,
                Approval.action_digest == digest,
            )
            .values(state=state, approved_by=approved_by)
            .returning(Approval)
            .execution_options(populate_existing=True, synchronize_session="fetch")
        )
        approval = result.scalar_one_or_none()
        if approval is None:
            await self.get_approval(approval_id)  # Preserve not-found semantics.
            raise AuthorizationError(
                "Approval is not eligible, is stale, or requires a distinct approver",
                code="invalid_approval_state",
            )
        return approval

    async def expire_approvals(self) -> int:
        """Expire all pending approvals past their expiration time.

        Returns:
            The number of approvals expired.
        """
        now = datetime.now(UTC)
        result = await self.session.execute(
            update(Approval)
            .where(
                Approval.state == "pending",
                Approval.expires_at <= now,
            )
            .values(state="expired")
            .returning(Approval.id)
            .execution_options(synchronize_session="fetch")
        )
        expired = result.scalars().all()
        if expired:
            try:
                await self.session.commit()
            except Exception as exc:
                await self.session.rollback()
                logger.error(
                    "Failed to persist approval expiry",
                    extra={"error": str(exc)},
                )
                raise
        logger.info("Expired %d pending approvals", len(expired))
        return len(expired)

    async def _locked_task(self, task_id: UUID) -> Task | None:
        result = await self.session.execute(
            select(Task)
            .where(Task.id == task_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def _was_consumed(self, task_id: UUID, digest: str) -> bool:
        result = await self.session.execute(
            select(Approval.id)
            .where(
                Approval.task_id == task_id,
                Approval.action_digest == digest,
                Approval.state == "consumed",
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def is_approved(self, task_id: UUID) -> bool:
        """Check a live eligible action binding without authorizing execution."""
        task = await self._locked_task(task_id)
        if task is None or task.state not in ("queued", "blocked"):
            return False
        digest = task_action_digest(task)
        if await self._was_consumed(task_id, digest):
            return False
        result = await self.session.execute(
            select(Approval.id)
            .where(
                Approval.task_id == task_id,
                Approval.action_digest == digest,
                Approval.requested_by == task.user_id,
                Approval.approved_by != Approval.requested_by,
                Approval.state == "granted",
                Approval.expires_at > datetime.now(UTC),
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def consume_approval(self, task: Task) -> bool:
        """Reserve one approved action before execution; crashes fail closed.

        PostgreSQL row locking serializes decisions and consumption per task.
        Compare against the caller's snapshot before refreshing the task.
        Multiple grants for the same action are consumed together.
        """
        expected = task_action_digest(task)
        current = await self._locked_task(task.id)
        if (
            current is None
            or current.state not in ("queued", "blocked")
            or task_action_digest(current) != expected
            or await self._was_consumed(current.id, expected)
        ):
            return False
        result = await self.session.execute(
            update(Approval)
            .where(
                Approval.task_id == current.id,
                Approval.action_digest == expected,
                Approval.requested_by == current.user_id,
                Approval.approved_by != Approval.requested_by,
                Approval.state == "granted",
                Approval.expires_at > datetime.now(UTC),
            )
            .values(state="consumed")
            .returning(Approval.id)
            .execution_options(synchronize_session="fetch")
        )
        if not result.scalars().all():
            return False
        await self.session.commit()
        return True
