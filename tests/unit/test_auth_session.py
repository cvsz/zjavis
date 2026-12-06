"""Unit tests for session revocation enforcement in ``get_current_user()``.

These tests verify that a bearer token is rejected when its corresponding
``Session`` record is missing, revoked, or expired, and accepted when the
session is valid. They use a fake async session so they run without a live
PostgreSQL database.

Covers the gap found in the deep audit: ``POST /api/v1/auth/login`` creates
a ``Session`` record (``token_hash``, ``is_revoked=False``, ``expires_at``)
but ``get_current_user()`` previously never queried it, so revocation was
not actually enforced.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from jarvis.auth import get_current_user
from jarvis.core.exceptions import AuthenticationError
from jarvis.core.security import create_access_token
from jarvis.db.models import Session as DbSession
from jarvis.db.models import User


class _FakeResult:
    """Stub SQLAlchemy result returning a single configured value."""

    def __init__(self, value) -> None:
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _FakeSession:
    """Stub async session returning a User then a DbSession row."""

    def __init__(self, user, session_record) -> None:
        self._results = [user, session_record]
        self._index = 0

    async def execute(self, stmt):
        value = self._results[self._index]
        self._index += 1
        return _FakeResult(value)


def _make_user(active: bool = True) -> User:
    user = MagicMock(spec=User)
    user.id = uuid4()
    user.is_active = active
    return user


def _make_session_record(
    user_id,
    *,
    is_revoked: bool = False,
    expires_at: datetime | None = None,
) -> DbSession:
    record = MagicMock(spec=DbSession)
    record.user_id = user_id
    record.is_revoked = is_revoked
    record.expires_at = expires_at
    return record


async def _call(get_session, token: str):
    return await get_current_user(get_session, f"Bearer {token}")


@pytest.mark.asyncio
async def test_get_current_user_accepts_valid_session() -> None:
    """A valid (non-revoked, non-expired) session returns the user."""
    user = _make_user()
    token = create_access_token(subject=str(user.id))
    session_record = _make_session_record(
        user_id=user.id,
        is_revoked=False,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )
    result = await _call(_FakeSession(user, session_record), token)
    assert result is user


@pytest.mark.asyncio
async def test_get_current_user_rejects_no_session_record() -> None:
    """A token with no Session record is rejected."""
    user = _make_user()
    token = create_access_token(subject=str(user.id))
    with pytest.raises(AuthenticationError, match="Session not found"):
        await _call(_FakeSession(user, None), token)


@pytest.mark.asyncio
async def test_get_current_user_rejects_revoked_session() -> None:
    """A revoked session is rejected even though the token is valid."""
    user = _make_user()
    token = create_access_token(subject=str(user.id))
    session_record = _make_session_record(
        user_id=user.id,
        is_revoked=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )
    with pytest.raises(AuthenticationError, match="revoked"):
        await _call(_FakeSession(user, session_record), token)


@pytest.mark.asyncio
async def test_get_current_user_rejects_expired_session() -> None:
    """An expired session is rejected even when not revoked."""
    user = _make_user()
    token = create_access_token(subject=str(user.id))
    session_record = _make_session_record(
        user_id=user.id,
        is_revoked=False,
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    with pytest.raises(AuthenticationError, match="expired"):
        await _call(_FakeSession(user, session_record), token)


@pytest.mark.asyncio
async def test_get_current_user_rejects_inactive_user() -> None:
    """An inactive user is rejected before the session check."""
    user = _make_user(active=False)
    token = create_access_token(subject=str(user.id))
    session_record = _make_session_record(
        user_id=user.id,
        is_revoked=False,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )
    with pytest.raises(AuthenticationError, match="account is disabled"):
        await _call(_FakeSession(user, session_record), token)


@pytest.mark.asyncio
async def test_get_current_user_rejects_invalid_token() -> None:
    """A malformed bearer token is rejected before any session lookup."""
    user = _make_user()
    with pytest.raises(AuthenticationError, match="Invalid or expired token"):
        await _call(_FakeSession(user, None), "not-a-real-token")


@pytest.mark.asyncio
async def test_get_current_user_rejects_missing_authorization_header() -> None:
    """A missing Authorization header is rejected."""
    user = _make_user()
    with pytest.raises(AuthenticationError, match="Missing or invalid"):
        await get_current_user(_FakeSession(user, None), None)
