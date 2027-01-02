"""Exercise real SQL filtering against disposable synthetic memory records."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from jarvis.ai.memory import (
    LocalEmbeddingFunction,
    MemoryService,
    generate_content_hash,
    serialize_embedding,
)
from jarvis.db.models import Memory


class SessionAdapter:
    def __init__(self, session):
        self.session = session

    def add(self, value):
        self.session.add(value)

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
    Memory.__table__.create(engine)
    yield engine
    engine.dispose()


def seed(session, tenant, user, *, expired=False):
    content = "synthetic duplicate"
    memory = Memory(
        tenant_id=tenant,
        user_id=user,
        memory_type="semantic",
        content=content,
        content_hash=generate_content_hash(content),
        embedding=serialize_embedding(LocalEmbeddingFunction().embed([content])[0]),
        expires_at=datetime.now(UTC) - timedelta(days=1) if expired else None,
    )
    session.add(memory)
    session.commit()
    return memory


@pytest.mark.asyncio
async def test_dedup_does_not_return_another_users_memory(db):
    tenant, owner, caller = uuid4(), uuid4(), uuid4()
    with Session(db) as session:
        old = seed(session, tenant, owner)
        service = MemoryService(SessionAdapter(session))
        created = await service.add_memory(
            tenant_id=tenant,
            user_id=caller,
            memory_type="semantic",
            content=old.content,
        )
        assert created.user_id == caller
        assert created.id != old.id


@pytest.mark.asyncio
async def test_expired_memory_is_not_in_keyword_results(db):
    tenant, user = uuid4(), uuid4()
    with Session(db) as session:
        seed(session, tenant, user, expired=True)
        service = MemoryService(SessionAdapter(session))
        assert not await service.search_memories(tenant_id=tenant, user_id=user)


@pytest.mark.asyncio
async def test_expired_memory_is_not_returned_by_id(db):
    tenant, user = uuid4(), uuid4()
    with Session(db) as session:
        item = seed(session, tenant, user, expired=True)
        service = MemoryService(SessionAdapter(session))
        assert await service.get_memory(item.id, tenant) is None


@pytest.mark.asyncio
async def test_same_tenant_get_delete_and_semantic_are_user_scoped(db):
    tenant, owner, caller = uuid4(), uuid4(), uuid4()
    with Session(db) as session:
        item = seed(session, tenant, owner)
        service = MemoryService(SessionAdapter(session))
        assert await service.get_memory(item.id, tenant, user_id=caller) is None
        assert not await service.delete_memory(item.id, tenant, user_id=caller)
        assert not await service.search_memories_semantic(
            tenant_id=tenant, user_id=caller, query="synthetic"
        )
        assert await service.get_memory(item.id, tenant, user_id=owner) is not None
        owner_results = await service.search_memories_semantic(
            tenant_id=tenant, user_id=owner, query="synthetic duplicate"
        )
        assert [memory.id for memory, _ in owner_results] == [item.id]


@pytest.mark.asyncio
async def test_expired_memory_is_not_in_semantic_results_or_stats(db):
    tenant, user = uuid4(), uuid4()
    with Session(db) as session:
        seed(session, tenant, user, expired=True)
        service = MemoryService(SessionAdapter(session))
        assert not await service.search_memories_semantic(
            tenant_id=tenant, user_id=user, query="synthetic duplicate"
        )
        assert (await service.get_memory_stats(tenant, user_id=user))["total"] == 0


@pytest.mark.asyncio
async def test_conversation_dedup_preserves_distinct_provenance(db):
    tenant, owner = uuid4(), uuid4()
    with Session(db) as session:
        service = MemoryService(SessionAdapter(session))
        first = await service.add_memory(
            tenant_id=tenant,
            user_id=owner,
            memory_type="conversation",
            content="same text",
            source_type="conversation",
            source_id="fixture-a",
        )
        second = await service.add_memory(
            tenant_id=tenant,
            user_id=owner,
            memory_type="conversation",
            content="same text",
            source_type="conversation",
            source_id="fixture-b",
        )
        assert first.id != second.id
        assert [
            item.id
            for item in await service.search_memories(
                tenant_id=tenant,
                user_id=owner,
                source_type="conversation",
                source_id="fixture-b",
            )
        ] == [second.id]


@pytest.mark.asyncio
async def test_memory_persistence_error_does_not_log_private_content(db, caplog):
    class FailingSession(SessionAdapter):
        async def commit(self):
            raise RuntimeError("synthetic-private-memory-marker")

    with Session(db) as session:
        service = MemoryService(FailingSession(session))
        with pytest.raises(RuntimeError):
            await service.add_memory(
                tenant_id=uuid4(),
                user_id=uuid4(),
                memory_type="semantic",
                content="synthetic-private-memory-marker",
            )
    assert not any(
        "synthetic-private-memory-marker" in str(record.__dict__)
        for record in caplog.records
    )
