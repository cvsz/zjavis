"""Test actual session rotation and token validation using disposable SQL rows."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from jarvis.api import auth as api
from jarvis.auth import get_current_user
from jarvis.core.exceptions import AuthenticationError
from jarvis.core.security import hash_password
from jarvis.db.models import Organization, Tenant, User
from jarvis.db.models import Session as DbSession


class ResultAdapter:
    def __init__(self, result):
        self.result = result

    @staticmethod
    def normalize(row):
        # SQLite fixture-only timezone adaptation; PostgreSQL uses timestamptz.
        if isinstance(row, DbSession):
            for name in ("expires_at", "refresh_expires_at"):
                value = getattr(row, name, None)
                if value is not None and value.tzinfo is None:
                    set_committed_value(row, name, value.replace(tzinfo=UTC))
        return row

    def scalar_one_or_none(self):
        return self.normalize(self.result.scalar_one_or_none())

    def one_or_none(self):
        row = self.result.one_or_none()
        if row is not None:
            for value in row:
                self.normalize(value)
        return row


class Adapter:
    def __init__(self, session):
        self.session = session

    async def execute(self, statement):
        return ResultAdapter(self.session.execute(statement))

    async def commit(self):
        self.session.commit()

    async def rollback(self):
        self.session.rollback()

    async def refresh(self, value):
        self.session.refresh(value)
        ResultAdapter.normalize(value)

    def add(self, value):
        self.session.add(value)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    for model in (Organization, User, Tenant, DbSession):
        model.__table__.create(engine)
    with Session(engine) as session:
        org = Organization(name="Synthetic org", slug="fixture")
        session.add(org)
        session.flush()
        session.add_all(
            [
                User(
                    organization_id=org.id,
                    username="fixture",
                    email="fixture@example.invalid",
                    password_hash=hash_password("fixture"),
                    is_active=True,
                ),
                Tenant(
                    organization_id=org.id,
                    name="fixture",
                    slug=uuid4().hex,
                    is_active=True,
                ),
            ]
        )
        session.commit()
    yield engine
    engine.dispose()


async def login(session):
    return await api.login(
        api.LoginRequest(username="fixture", user_pwd="fixture"),
        response=Response(),
        session=Adapter(session),
    )


@pytest.mark.asyncio
async def test_rotation_invalidates_old_access_and_refresh(db):
    with Session(db) as session:
        first = await login(session)
        new = await api.refresh(
            api.RefreshRequest(refresh_token=first.refresh_token),
            response=Response(),
            session=Adapter(session),
        )
        assert new.access_token != first.access_token
        assert new.refresh_token != first.refresh_token
        with pytest.raises(AuthenticationError):
            await get_current_user(Adapter(session), f"Bearer {first.access_token}")
        assert (
            await get_current_user(Adapter(session), f"Bearer {new.access_token}")
        ).username == "fixture"
        with pytest.raises(HTTPException) as rejected:
            await api.refresh(
                api.RefreshRequest(refresh_token=first.refresh_token),
                response=Response(),
                session=Adapter(session),
            )
        assert rejected.value.status_code == 401


@pytest.mark.asyncio
async def test_logout_invalidates_rotated_refresh(db):
    with Session(db) as session:
        first = await login(session)
        new = await api.refresh(
            api.RefreshRequest(refresh_token=first.refresh_token),
            response=Response(),
            session=Adapter(session),
        )
        await api.logout(
            session=Adapter(session), authorization=f"Bearer {new.access_token}"
        )
        with pytest.raises(HTTPException) as rejected:
            await api.refresh(
                api.RefreshRequest(refresh_token=new.refresh_token),
                response=Response(),
                session=Adapter(session),
            )
        assert rejected.value.status_code == 401


@pytest.mark.asyncio
async def test_expired_refresh_rejected(db):
    with Session(db) as session:
        first = await login(session)
        row = session.execute(select(DbSession)).scalar_one()
        row.refresh_expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.commit()
        with pytest.raises(HTTPException) as rejected:
            await api.refresh(
                api.RefreshRequest(refresh_token=first.refresh_token),
                response=Response(),
                session=Adapter(session),
            )
        assert rejected.value.status_code == 401


@pytest.mark.asyncio
async def test_refresh_hash_only_and_absolute_deadline_unchanged(db):
    import hashlib

    with Session(db) as session:
        first = await login(session)
        stored = session.execute(select(DbSession)).scalar_one()
        assert (
            stored.refresh_token_hash
            == hashlib.sha256(first.refresh_token.encode()).hexdigest()
        )
        assert stored.refresh_token_hash != first.refresh_token
        deadline = stored.refresh_expires_at
        stored.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.commit()
        response = Response()
        new = await api.refresh(
            api.RefreshRequest(refresh_token=first.refresh_token),
            response=response,
            session=Adapter(session),
        )
        assert response.headers["Cache-Control"] == "no-store"
        session.refresh(stored)
        assert stored.refresh_expires_at == deadline
        assert (
            stored.refresh_token_hash
            == hashlib.sha256(new.refresh_token.encode()).hexdigest()
        )


@pytest.mark.asyncio
async def test_prior_signed_access_can_revoke_rotated_session_only(db):
    with Session(db) as session:
        first = await login(session)
        second = await login(session)
        new = await api.refresh(
            api.RefreshRequest(refresh_token=first.refresh_token),
            response=Response(),
            session=Adapter(session),
        )
        with pytest.raises(AuthenticationError):
            await get_current_user(Adapter(session), f"Bearer {first.access_token}")
        await api.logout(
            session=Adapter(session), authorization=f"Bearer {first.access_token}"
        )
        with pytest.raises(AuthenticationError):
            await get_current_user(Adapter(session), f"Bearer {new.access_token}")
        with pytest.raises(HTTPException):
            await api.refresh(
                api.RefreshRequest(refresh_token=new.refresh_token),
                response=Response(),
                session=Adapter(session),
            )
        assert (
            await get_current_user(Adapter(session), f"Bearer {second.access_token}")
        ).username == "fixture"


@pytest.mark.asyncio
@pytest.mark.parametrize("condition", ["legacy", "disabled-user", "disabled-tenant"])
async def test_refresh_does_not_revive_legacy_or_disabled_identity(db, condition):
    with Session(db) as session:
        first = await login(session)
        if condition == "legacy":
            row = session.execute(select(DbSession)).scalar_one()
            row.refresh_token_hash = None
            row.refresh_expires_at = None
        elif condition == "disabled-user":
            session.execute(select(User)).scalar_one().is_active = False
        else:
            session.execute(select(Tenant)).scalar_one().is_active = False
        session.commit()
        with pytest.raises(HTTPException) as rejected:
            await api.refresh(
                api.RefreshRequest(refresh_token=first.refresh_token),
                response=Response(),
                session=Adapter(session),
            )
        assert rejected.value.status_code == 401
