"""Verify production role reads and identity selection using synthetic SQL rows."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from jarvis.auth import (
    authenticate_user,
    get_or_create_user_tenant,
    get_user_permissions,
)
from jarvis.core.config import settings
from jarvis.core.exceptions import AuthenticationError, AuthorizationError
from jarvis.core.security import Permission, hash_password
from jarvis.db.models import (
    Organization,
    Role,
    RoleBinding,
    RolePermission,
    Tenant,
    User,
)
from jarvis.db.models import Permission as DbPermission


class SessionAdapter:
    def __init__(self, session):
        self.session = session

    def add(self, value):
        self.session.add(value)

    async def execute(self, statement):
        return self.session.execute(statement)

    async def flush(self):
        self.session.flush()

    async def commit(self):
        self.session.commit()

    async def rollback(self):
        self.session.rollback()

    async def refresh(self, value):
        self.session.refresh(value)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    for model in (
        Organization,
        User,
        Tenant,
        Role,
        DbPermission,
        RolePermission,
        RoleBinding,
    ):
        model.__table__.create(engine)
    yield engine
    engine.dispose()


def user_and_tenant(session, *, active=True, username="fixture"):
    org = Organization(name=f"Synthetic org {uuid4().hex}", slug=uuid4().hex)
    session.add(org)
    session.flush()
    user = User(
        organization_id=org.id,
        email="fixture@example.invalid",
        username=username,
        password_hash=hash_password("fixture-password"),
        is_active=True,
        is_superuser=False,
    )
    tenant = Tenant(
        organization_id=org.id,
        name="Synthetic tenant",
        slug=uuid4().hex,
        is_active=active,
    )
    session.add_all([user, tenant])
    session.commit()
    return user, tenant


@pytest.mark.asyncio
async def test_duplicate_username_is_generic_authentication_failure(db):
    with Session(db) as session:
        user_and_tenant(session)
        user_and_tenant(session)
        with pytest.raises(AuthenticationError, match="Invalid username or password"):
            await authenticate_user(
                SessionAdapter(session), "fixture", "fixture-password"
            )


@pytest.mark.asyncio
async def test_inactive_default_tenant_is_denied(db):
    with Session(db) as session:
        user, _ = user_and_tenant(session, active=False)
        with pytest.raises(AuthorizationError):
            await get_or_create_user_tenant(SessionAdapter(session), user)


@pytest.mark.asyncio
async def test_ambiguous_default_tenant_is_denied(db):
    with Session(db) as session:
        user, _ = user_and_tenant(session)
        session.add(
            Tenant(
                organization_id=user.organization_id,
                name="Other",
                slug="other",
                is_active=True,
            )
        )
        session.commit()
        with pytest.raises(AuthorizationError):
            await get_or_create_user_tenant(SessionAdapter(session), user)


@pytest.mark.asyncio
@pytest.mark.parametrize("active", [True, False])
async def test_foreign_or_inactive_explicit_tenant_is_denied(db, active):
    with Session(db) as session:
        user, tenant = user_and_tenant(session, active=active)
        if active:
            _, tenant = user_and_tenant(session, username="other")
        with pytest.raises(AuthorizationError):
            await get_user_permissions(
                SessionAdapter(session), user, tenant_id=tenant.id
            )


@pytest.mark.asyncio
async def test_production_permission_reads_never_regrant_revoked_permission(
    db, monkeypatch
):
    monkeypatch.setattr(settings, "app_env", "production")
    with Session(db) as session:
        user, tenant = user_and_tenant(session)
        role = Role(name="fixture-reader")
        permission = DbPermission(name=Permission.READ)
        session.add_all([role, permission])
        session.flush()
        binding = RoleBinding(user_id=user.id, role_id=role.id, tenant_id=tenant.id)
        grant = RolePermission(role_id=role.id, permission_id=permission.id)
        session.add_all([grant, binding])
        session.commit()
        service = SessionAdapter(session)
        assert await get_user_permissions(service, user, tenant.id) == {Permission.READ}
        session.delete(grant)
        session.commit()
        assert await get_user_permissions(service, user, tenant.id) == set()
        session.delete(binding)
        session.commit()
        assert await get_user_permissions(service, user, tenant.id) == set()
        assert (
            session.execute(
                select(Role).where(Role.name == "user")
            ).scalar_one_or_none()
            is None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("environment", ["production", "staging"])
async def test_non_development_does_not_create_missing_tenant(
    db, monkeypatch, environment
):
    monkeypatch.setattr(settings, "app_env", environment)
    with Session(db) as session:
        user, tenant = user_and_tenant(session)
        session.execute(delete(Tenant).where(Tenant.id == tenant.id))
        session.commit()
        with pytest.raises(AuthorizationError):
            await get_or_create_user_tenant(SessionAdapter(session), user)
        assert session.execute(select(Tenant)).scalars().all() == []
