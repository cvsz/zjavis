"""Durable global admission ledger for budget-enabled production inference."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select

from jarvis.core.exceptions import ProviderError
from jarvis.db.models import ModelBudgetReservation, ModelBudgetWindow
from jarvis.db.session import async_session

# Stable database-scoped namespace: ZJ budget. Transaction-level lock, never
# held across provider I/O; all production replicas share the same database.
_LOCK = 0x5A4A425544474554
_DB_TIMEOUT = 5


@dataclass(frozen=True)
class Reservation:
    id: UUID
    tokens: int


async def reserve(
    *, provider: str, model: str, tokens: int, limit: int, window_seconds: int
) -> Reservation:
    """Commit a conservative charge before inference can begin."""
    if not (1 <= tokens <= limit <= 2**31 - 1 and 1 <= window_seconds <= 2**31 - 1):
        raise ProviderError("Model budget exceeded or configuration invalid")
    try:
        async with asyncio.timeout(_DB_TIMEOUT), async_session.begin() as session:
            await session.execute(select(func.pg_advisory_xact_lock(_LOCK)))
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            window = (
                await session.execute(
                    select(ModelBudgetWindow)
                    .order_by(ModelBudgetWindow.started_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if window is None or now >= window.ends_at:
                window = ModelBudgetWindow(
                    id=uuid4(),
                    started_at=now,
                    ends_at=now + timedelta(seconds=window_seconds),
                    limit=limit,
                    window_seconds=window_seconds,
                    charged=0,
                )
                session.add(window)
                await session.flush()
            elif window.limit != limit or window.window_seconds != window_seconds:
                raise ProviderError(
                    "Model budget configuration differs from active window"
                )
            if window.charged + tokens > window.limit:
                raise ProviderError("Model budget exceeded")
            reservation = Reservation(uuid4(), tokens)
            window.charged += tokens
            session.add(
                ModelBudgetReservation(
                    id=reservation.id,
                    window_id=window.id,
                    provider=provider,
                    model=model,
                    reserved=tokens,
                    charged=tokens,
                    settled=False,
                )
            )
        return reservation  # transaction has committed
    except ProviderError:
        raise
    except Exception:  # noqa: BLE001 - provider admission must fail closed
        raise ProviderError("Model budget store unavailable") from None


async def settle(reservation: Reservation, *, actual: int) -> None:
    """Idempotently reconcile a successful request against its original window.

    Failure or cancellation leaves the committed reservation charged; no
    attempt to infer usage or refund an ambiguous provider request.
    """
    if type(actual) is not int or not 1 <= actual <= reservation.tokens:
        return
    try:
        async with asyncio.timeout(_DB_TIMEOUT), async_session.begin() as session:
            await session.execute(select(func.pg_advisory_xact_lock(_LOCK)))
            row = await session.get(ModelBudgetReservation, reservation.id)
            if row is None or row.settled:
                return
            if row.reserved != reservation.tokens:
                raise ProviderError("Model budget reservation mismatch")
            window = await session.get(ModelBudgetWindow, row.window_id)
            if window is None or window.charged < row.charged:
                raise ProviderError("Model budget window inconsistent")
            window.charged += actual - row.charged
            row.charged = actual
            row.settled = True
    except ProviderError:
        raise
    except Exception:  # noqa: BLE001 - report sanitized store failure
        raise ProviderError("Model budget store unavailable") from None


async def current_usage() -> dict[str, int]:
    """Read durable current-window usage including unreconciled reservations."""
    try:
        async with asyncio.timeout(_DB_TIMEOUT), async_session() as session:
            result = await session.execute(
                select(
                    ModelBudgetReservation.provider,
                    ModelBudgetReservation.model,
                    func.sum(ModelBudgetReservation.charged),
                )
                .join(
                    ModelBudgetWindow,
                    ModelBudgetWindow.id == ModelBudgetReservation.window_id,
                )
                .where(ModelBudgetWindow.ends_at > func.clock_timestamp())
                .group_by(ModelBudgetReservation.provider, ModelBudgetReservation.model)
            )
            return {
                f"{provider}:{model}": int(charged)
                for provider, model, charged in result
            }
    except Exception:  # noqa: BLE001 - report sanitized store failure
        raise ProviderError("Model budget store unavailable") from None
