from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from store_api.settings import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    # pool_pre_ping replaces connections that died while idle (e.g. after a Postgres restart).
    return create_async_engine(settings.database_url(), pool_pre_ping=True)
