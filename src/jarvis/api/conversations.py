"""Conversation API endpoints.

Provides conversation and message CRUD operations with tenant isolation.
Integrates with the AI model gateway for AI responses.
"""

from __future__ import annotations

import json
import re
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from jarvis.ai.gateway import gateway
from jarvis.api.auth import get_current_user
from jarvis.auth import get_or_create_user_tenant, require_policy
from jarvis.core.exceptions import NotFoundError, ProviderError, ValidationError
from jarvis.core.logging import get_logger
from jarvis.core.security import Permission
from jarvis.db import get_session
from jarvis.db.models import Conversation, Message

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])

# Dangerous patterns to reject in user input (prompt injection / XSS attempt)
_DANGEROUS_PATTERNS = [
    re.compile(r"<script\b[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL),
    re.compile(r"javascript:", re.IGNORECASE),
    re.compile(r"on\w+\s*=", re.IGNORECASE),
    re.compile(r"ignore\s+previous\s+instructions", re.IGNORECASE),
    re.compile(r"system\s*:\s*you\s+are", re.IGNORECASE),
]


def sanitize_message_content(content: str) -> str:
    """Sanitize user-provided message content.

    Removes dangerous HTML/script patterns and normalizes whitespace.
    Raises ValidationError if content contains blocked patterns.
    """
    for pattern in _DANGEROUS_PATTERNS:
        if pattern.search(content):
            raise ValidationError(
                "Message content contains blocked patterns",
                code="blocked_content",
                details={"pattern": pattern.pattern},
            )
    # Normalize whitespace
    return re.sub(r"\s+", " ", content).strip()


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=500)


class ConversationResponse(BaseModel):
    id: str
    tenant_id: str
    user_id: str
    title: str | None
    is_archived: bool


class MessageCreate(BaseModel):
    role: Literal["user", "assistant"] = Field(
        default="user",
        description="Message role (client may only create user/assistant messages)",
    )
    content: str = Field(..., min_length=1)


class MessageResponse(BaseModel):
    id: str
    conversation_id: str
    role: str
    content: str
    token_count: int | None


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    task_type: str = Field(default="default", max_length=50)
    stream: bool = Field(default=False)


class ChatResponse(BaseModel):
    conversation_id: str
    user_message_id: str
    assistant_message_id: str
    response: str
    usage: dict[str, int]


@router.post(
    "", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED
)
async def create_conversation(
    request: ConversationCreate,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.DATABASE_MUTATE,
            action="create conversation",
            risk_level="low",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> ConversationResponse:
    """Create a new conversation for the authenticated user."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    safe_title = sanitize_message_content(request.title) if request.title else None
    conversation = Conversation(
        tenant_id=tenant.id,
        user_id=user.id,
        title=safe_title,
    )
    session.add(conversation)
    await session.commit()
    await session.refresh(conversation)
    logger.info("Conversation created", extra={"conversation_id": str(conversation.id)})
    return ConversationResponse(
        id=str(conversation.id),
        tenant_id=str(conversation.tenant_id),
        user_id=str(conversation.user_id),
        title=conversation.title,
        is_archived=conversation.is_archived,
    )


@router.get("", response_model=list[ConversationResponse])
async def list_conversations(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(required_permission=Permission.READ, action="list conversations")
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> list[ConversationResponse]:
    """List conversations for the authenticated user."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    result = await session.execute(
        select(Conversation).where(
            Conversation.user_id == user.id,
            Conversation.tenant_id == tenant.id,
        )
    )
    conversations = result.scalars().all()
    return [
        ConversationResponse(
            id=str(c.id),
            tenant_id=str(c.tenant_id),
            user_id=str(c.user_id),
            title=c.title,
            is_archived=c.is_archived,
        )
        for c in conversations
    ]


@router.get("/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(
    conversation_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(required_permission=Permission.READ, action="get conversation")
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> ConversationResponse:
    """Get a single conversation by ID."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    result = await session.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user.id,
            Conversation.tenant_id == tenant.id,
        )
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise NotFoundError(f"Conversation not found: {conversation_id}")
    return ConversationResponse(
        id=str(conversation.id),
        tenant_id=str(conversation.tenant_id),
        user_id=str(conversation.user_id),
        title=conversation.title,
        is_archived=conversation.is_archived,
    )


@router.post(
    "/{conversation_id}/messages",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_message(
    conversation_id: UUID,
    request: MessageCreate,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.DATABASE_MUTATE,
            action="create message",
            risk_level="low",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> MessageResponse:
    """Add a message to a conversation."""
    user = await get_current_user(session, authorization)
    tenant = await get_or_create_user_tenant(session, user)
    result = await session.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user.id,
            Conversation.tenant_id == tenant.id,
        )
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise NotFoundError(f"Conversation not found: {conversation_id}")
    # Sanitize message content
    safe_content = sanitize_message_content(request.content)
    message = Message(
        conversation_id=conversation_id,
        role=request.role,
        content=safe_content,
    )
    session.add(message)
    try:
        await session.commit()
        await session.refresh(message)
    except Exception as exc:
        await session.rollback()
        logger.error(
            "Failed to persist message",
            extra={"message_id": str(message.id), "error": str(exc)},
        )
        raise
    logger.info(
        "Message created",
        extra={"message_id": str(message.id), "conversation_id": str(conversation_id)},
    )
    return MessageResponse(
        id=str(message.id),
        conversation_id=str(message.conversation_id),
        role=message.role,
        content=message.content,
        token_count=message.token_count,
    )


def _require_chat_gateway() -> None:
    """Reject unavailable production inference before persisting any message."""
    try:
        gateway.require_enabled()
    except ProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Model gateway is disabled",
        ) from exc


@router.post(
    "/{conversation_id}/chat",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
)
async def chat(
    conversation_id: UUID,
    request: ChatRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.DATABASE_MUTATE,
            action="send chat message",
            risk_level="low",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> ChatResponse:
    """Send a message and get an AI response.

    Creates a user message, then generates an AI response using the
    model gateway. Returns both messages with the AI response.
    """
    user = await get_current_user(session, authorization)
    _require_chat_gateway()
    tenant = await get_or_create_user_tenant(session, user)

    result = await session.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user.id,
            Conversation.tenant_id == tenant.id,
        )
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise NotFoundError(f"Conversation not found: {conversation_id}")

    # Sanitize user message content
    safe_message = sanitize_message_content(request.message)

    # Create user message
    user_message = Message(
        conversation_id=conversation_id,
        role="user",
        content=safe_message,
    )
    session.add(user_message)
    await session.commit()
    await session.refresh(user_message)

    # Build conversation context from recent messages
    result = await session.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(10)
    )
    recent_messages = list(result.scalars().all())
    recent_messages.reverse()  # Chronological order

    # Build messages for model gateway
    messages = [{"role": m.role, "content": m.content} for m in recent_messages]

    # Call model gateway
    try:
        result = await gateway.complete(
            task_type=request.task_type,
            messages=messages,
        )
    except Exception as exc:
        await session.rollback()
        logger.error(
            "Model gateway failed during chat",
            extra={
                "conversation_id": str(conversation_id),
                "error": str(exc),
            },
        )
        raise

    # Create assistant message
    assistant_message = Message(
        conversation_id=conversation_id,
        role="assistant",
        content=result["response"],
        token_count=result.get("usage", {}).get("total_tokens"),
    )
    session.add(assistant_message)
    await session.commit()
    await session.refresh(assistant_message)

    logger.info(
        "Conversation message exchanged",
        extra={
            "conversation_id": str(conversation_id),
            "user_message_id": str(user_message.id),
            "assistant_message_id": str(assistant_message.id),
            "provider": result.get("provider"),
            "model": result.get("model"),
        },
    )

    return ChatResponse(
        conversation_id=str(conversation_id),
        user_message_id=str(user_message.id),
        assistant_message_id=str(assistant_message.id),
        response=result["response"],
        usage=result.get("usage", {}),
    )


@router.post(
    "/{conversation_id}/chat/stream",
    status_code=status.HTTP_200_OK,
)
async def chat_stream(
    conversation_id: UUID,
    request: ChatRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: None = Depends(
        require_policy(
            required_permission=Permission.DATABASE_MUTATE,
            action="stream chat message",
            risk_level="low",
        )
    ),
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    """Send a message and get a streaming AI response.

    Creates a user message, then streams the AI response using the
    model gateway's streaming capability.
    """
    user = await get_current_user(session, authorization)
    _require_chat_gateway()
    tenant = await get_or_create_user_tenant(session, user)

    result = await session.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user.id,
            Conversation.tenant_id == tenant.id,
        )
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise NotFoundError(f"Conversation not found: {conversation_id}")

    # Sanitize user message content
    safe_message = sanitize_message_content(request.message)

    # Create user message
    user_message = Message(
        conversation_id=conversation_id,
        role="user",
        content=safe_message,
    )
    session.add(user_message)
    await session.commit()
    await session.refresh(user_message)

    # Build conversation context
    result_msgs = await session.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(10)
    )
    recent_messages = list(result_msgs.scalars().all())
    recent_messages.reverse()

    messages = [{"role": m.role, "content": m.content} for m in recent_messages]

    async def stream_generator():
        """Stream AI response chunks and save complete response."""
        full_response = ""
        try:
            async for chunk in gateway.complete_stream(
                task_type=request.task_type,
                messages=messages,
            ):
                content = chunk.get("content", "")
                if content:
                    full_response += content
                    yield f"data: {json.dumps({'content': content, 'done': False})}\n\n"
        except Exception as exc:  # noqa: BLE001 - catch all streaming errors gracefully
            logger.error(
                "Streaming error",
                extra={"conversation_id": str(conversation_id), "error": str(exc)},
            )
            yield f"data: {json.dumps({'error': str(exc), 'done': True})}\n\n"
            return

        # Save assistant message after streaming
        try:
            assistant_message = Message(
                conversation_id=conversation_id,
                role="assistant",
                content=full_response,
            )
            session.add(assistant_message)
            await session.commit()
            await session.refresh(assistant_message)
        except Exception as exc:  # noqa: BLE001 - roll back on save failure
            await session.rollback()
            logger.error(
                "Failed to persist streamed assistant message",
                extra={
                    "conversation_id": str(conversation_id),
                    "error": str(exc),
                },
            )

        logger.info(
            "Streaming conversation complete",
            extra={
                "conversation_id": str(conversation_id),
                "user_message_id": str(user_message.id),
                "assistant_message_id": str(assistant_message.id),
            },
        )

        yield f"data: {json.dumps({'content': '', 'done': True, 'message_id': str(assistant_message.id)})}\n\n"

    return StreamingResponse(
        stream_generator(),
        media_type="text/event-stream",
    )
