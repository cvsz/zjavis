"""Authentication routes: login, token, user info."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from jarvis.auth import (
    authenticate_user,
    create_tokens_for_user,
    get_current_user,
    get_or_create_user_tenant,
    require_superuser,
)
from jarvis.core.config import settings
from jarvis.core.exceptions import AuthenticationError
from jarvis.core.logging import get_logger
from jarvis.core.security import decode_access_token
from jarvis.db import get_session
from jarvis.db.models import Session as DbSession
from jarvis.db.models import Tenant, User

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=255)
    user_pwd: str = Field(..., min_length=1)


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: SecretStr


class UserResponse(BaseModel):
    id: str
    username: str
    email: str
    is_active: bool
    is_superuser: bool


@router.post(
    "/login", response_model=LoginResponse, summary="Authenticate and obtain tokens"
)
async def login(
    request: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),  # noqa: B008
) -> LoginResponse:
    """Authenticate a user and return access/refresh tokens.

    Valid credentials return a bearer token pair. Invalid credentials
    return 401 without revealing whether the username exists.
    """
    try:
        user = await authenticate_user(session, request.username, request.user_pwd)
    except AuthenticationError:
        # Return generic failure to avoid user enumeration
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )
    session_id = uuid4()
    now = datetime.now(UTC)
    refresh_deadline = now + timedelta(days=settings.refresh_token_expire_days)
    lifetime = min(
        timedelta(minutes=settings.access_token_expire_minutes),
        refresh_deadline - now,
    )
    tokens = create_tokens_for_user(user, session_id=session_id, expires_delta=lifetime)

    # Create session record for token tracking and revocation support.
    tenant = await get_or_create_user_tenant(session, user)
    session_record = DbSession(
        id=session_id,
        user_id=user.id,
        tenant_id=tenant.id,
        token_hash=hashlib.sha256(tokens["access_token"].encode("utf-8")).hexdigest(),
        expires_at=now + lifetime,
        refresh_token_hash=hashlib.sha256(
            tokens["refresh_token"].encode("utf-8")
        ).hexdigest(),
        refresh_expires_at=refresh_deadline,
        is_revoked=False,
    )
    session.add(session_record)
    try:
        await session.commit()
    except Exception as exc:
        await session.rollback()
        logger.error(
            "Failed to persist login session record",
            extra={"user_id": str(user.id), "error_type": type(exc).__name__},
        )
        raise

    logger.info(
        "User authenticated and session created",
        extra={"user_id": str(user.id), "session_id": str(session_record.id)},
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return LoginResponse(**tokens)


@router.post("/refresh", response_model=LoginResponse, summary="Rotate session tokens")
async def refresh(
    request: RefreshRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),  # noqa: B008
) -> LoginResponse:
    """Rotate a one-time refresh credential without extending session lifetime."""
    raw = request.refresh_token.get_secret_value()
    if not 40 <= len(raw) <= 128:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")
    old_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    now = datetime.now(UTC)
    result = await session.execute(
        select(DbSession, User)
        .join(User, User.id == DbSession.user_id)
        .join(Tenant, Tenant.id == DbSession.tenant_id)
        .where(
            DbSession.refresh_token_hash == old_hash,
            DbSession.refresh_expires_at > now,
            DbSession.is_revoked.is_(False),
            User.is_active.is_(True),
            Tenant.is_active.is_(True),
            Tenant.organization_id == User.organization_id,
        )
        .with_for_update(of=DbSession)
    )
    entry = result.one_or_none()
    if entry is None:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")
    record, user = entry
    now = datetime.now(UTC)
    lifetime = min(
        timedelta(minutes=settings.access_token_expire_minutes),
        record.refresh_expires_at - now,
    )
    if lifetime <= timedelta(0):
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")
    tokens = create_tokens_for_user(user, session_id=record.id, expires_delta=lifetime)
    rotated = await session.execute(
        update(DbSession)
        .where(
            DbSession.id == record.id,
            DbSession.refresh_token_hash == old_hash,
            DbSession.refresh_expires_at > now,
            DbSession.is_revoked.is_(False),
        )
        .values(
            token_hash=hashlib.sha256(
                tokens["access_token"].encode("utf-8")
            ).hexdigest(),
            refresh_token_hash=hashlib.sha256(
                tokens["refresh_token"].encode("utf-8")
            ).hexdigest(),
            expires_at=now + lifetime,
        )
        .returning(DbSession.id)
        .execution_options(synchronize_session="fetch")
    )
    if rotated.scalar_one_or_none() is None:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        logger.error("Failed to persist session rotation")
        raise
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return LoginResponse(**tokens)


@router.get("/me", response_model=UserResponse, summary="Get current user profile")
async def get_me(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> UserResponse:
    """Return the profile of the currently authenticated user."""
    user = await get_current_user(session, authorization)
    return UserResponse(
        id=str(user.id),
        username=user.username,
        email=user.email,
        is_active=user.is_active,
        is_superuser=user.is_superuser,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke the current access token's session",
)
async def logout(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> None:
    """Revoke the current access token's session.

    Invalidates the presented bearer token so it can no longer be used
    for authenticated requests. The session record is marked revoked so
    that ``get_current_user()`` rejects the token on subsequent requests.
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("Missing or invalid authorization header")
    token = authorization.split(" ", 1)[1]
    payload = decode_access_token(token)
    sid = payload.get("sid")
    if sid is not None:
        # A still-valid signed prior bearer may only revoke its own session
        # family after refresh; resource access still requires the current hash.
        try:
            session_id = UUID(str(sid))
            user_id = UUID(str(payload.get("sub")))
        except ValueError:
            raise AuthenticationError("Invalid token session") from None
        predicate = DbSession.id == session_id
    else:
        user = await get_current_user(session, authorization)
        user_id = user.id
        predicate = (
            DbSession.token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()
        )
    await session.execute(
        update(DbSession)
        .where(predicate, DbSession.user_id == user_id)
        .values(is_revoked=True, refresh_token_hash=None, refresh_expires_at=None)
        .execution_options(synchronize_session="fetch")
    )
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        logger.error("Failed to persist session revocation")
        raise
    logger.info("Session revoked", extra={"user_id": str(user_id)})


@router.post(
    "/superuser-check",
    summary="Verify superuser access (admin only)",
)
async def superuser_check(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, str]:
    """Require superuser access. Returns success if authorized."""
    user = await get_current_user(session, authorization)
    require_superuser(user)
    return {"status": "authorized", "user_id": str(user.id)}
