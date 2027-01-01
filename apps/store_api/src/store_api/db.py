from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from store_api.outbox import HASHES_KEY, Hashes
from store_api.settings import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    # pool_pre_ping replaces connections that died while idle (e.g. after a Postgres restart).
    return create_async_engine(settings.database_url(), pool_pre_ping=True)


def create_sessionmaker(
    engine: AsyncEngine, settings: Settings
) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: objects stay readable after commit, e.g. to build the response.
    # Every session carries the key events hash identifiers with (outbox.hashes): an event can
    # start deep in the code (orders.settle, the webhook worker), and the session is already
    # there, while the settings aren't.
    return async_sessionmaker(
        engine, expire_on_commit=False, info={HASHES_KEY: Hashes.from_settings(settings)}
    )


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """One database session per request (FastAPI dependency)."""
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as db:
        yield db
