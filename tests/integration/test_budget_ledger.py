"""PostgreSQL ledger tests isolated in a unique disposable fixture schema."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from jarvis.ai import budget
from jarvis.core.config import settings
from jarvis.core.exceptions import ProviderError
from jarvis.db.models import ModelBudgetReservation, ModelBudgetWindow
from jarvis.db.session import Base


@pytest.mark.asyncio
async def test_durable_budget_across_connections_and_restart(monkeypatch):
    schema = f"budget_fixture_{uuid4().hex}"
    admin = create_async_engine(settings.database_url)
    isolated_engines = []
    try:
        async with admin.begin() as connection:
            await connection.execute(CreateSchema(schema))
        # Both supported PostgreSQL driver connection APIs are explicit.
        if admin.dialect.driver == "asyncpg":
            options = {"server_settings": {"search_path": schema}}
        else:
            options = {"options": f"-csearch_path={schema}"}
        # Two independently pooled connections emulate separate workers.
        for _ in range(2):
            isolated_engines.append(
                create_async_engine(settings.database_url, connect_args=options)
            )
        first, second = isolated_engines
        async with first.begin() as connection:
            await connection.run_sync(
                lambda conn: Base.metadata.create_all(
                    conn,
                    tables=[
                        ModelBudgetWindow.__table__,
                        ModelBudgetReservation.__table__,
                    ],
                )
            )
        factory_one = async_sessionmaker(first, expire_on_commit=False)
        factory_two = async_sessionmaker(second, expire_on_commit=False)
        # The budget module uses its own session factory; force each sequential
        # operation onto a separate pool. Race independent sessions in one pool.
        monkeypatch.setattr(budget, "async_session", factory_one)
        results = await asyncio.gather(
            budget.reserve(
                provider="ollama",
                model="fixture",
                tokens=8,
                limit=10,
                window_seconds=3600,
            ),
            budget.reserve(
                provider="local",
                model="fixture",
                tokens=8,
                limit=10,
                window_seconds=3600,
            ),
            return_exceptions=True,
        )
        winners = [entry for entry in results if isinstance(entry, budget.Reservation)]
        losers = [entry for entry in results if isinstance(entry, ProviderError)]
        assert len(winners) == len(losers) == 1
        winner = winners[0]
        # Dispose the first pool without settling; durable charge survives.
        await first.dispose()
        monkeypatch.setattr(budget, "async_session", factory_two)
        assert sum((await budget.current_usage()).values()) == 8
        with pytest.raises(ProviderError, match="configuration differs"):
            await budget.reserve(
                provider="local",
                model="fixture",
                tokens=1,
                limit=11,
                window_seconds=3600,
            )
        with pytest.raises(ProviderError, match="exceeded"):
            await budget.reserve(
                provider="local",
                model="fixture",
                tokens=3,
                limit=10,
                window_seconds=3600,
            )
        await budget.settle(winner, actual=2)
        await budget.settle(winner, actual=1)  # replay must not issue second refund
        assert sum((await budget.current_usage()).values()) == 2
        crash = await budget.reserve(
            provider="local", model="fixture", tokens=8, limit=10, window_seconds=3600
        )
        assert sum((await budget.current_usage()).values()) == 10
        # Simulate the previous fixed window expiring without settlement.
        # Adjust only isolated schema, preserving duration and original charge.
        async with second.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE model_budget_windows "
                    "SET started_at = clock_timestamp() - interval '2 hours', "
                    "ends_at = clock_timestamp() - interval '1 hour'"
                )
            )
        new = await budget.reserve(
            provider="local", model="fixture", tokens=4, limit=10, window_seconds=3600
        )
        await budget.settle(
            crash, actual=1
        )  # late settlement applies only to old window
        assert sum((await budget.current_usage()).values()) == 4
        await budget.settle(new, actual=1)
        assert sum((await budget.current_usage()).values()) == 1
    finally:
        for engine in isolated_engines:
            await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        await admin.dispose()
