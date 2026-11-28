"""Real Postgres in a container: readiness follows the migration state; models match migrations."""

import asyncio
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

from store_api.app import create_app
from store_api.migrate import downgrade_to_base, upgrade
from store_api.models import Base
from store_api.settings import Settings

pytestmark = pytest.mark.integration


def test_ready_only_after_migrations_reach_head(db_settings: Settings) -> None:
    downgrade_to_base(db_settings)  # other tests may have migrated this database already
    with TestClient(create_app(db_settings)) as client:
        before = client.get("/readyz")
        assert before.status_code == 503
        assert before.json()["reason"] == "migrations"  # reachable, but never migrated

        upgrade(db_settings)
        assert client.get("/readyz").json() == {"status": "ok"}

        upgrade(db_settings)  # re-running is a no-op: migrations are idempotent at head
        assert client.get("/readyz").status_code == 200


def test_models_match_migrations(db_settings: Settings) -> None:
    """A model change without a migration (or the reverse) shows up here, not in production."""
    upgrade(db_settings)

    async def diff() -> list[Any]:
        engine = create_async_engine(db_settings.database_url())
        try:
            async with engine.connect() as conn:
                return await conn.run_sync(
                    lambda sync_conn: compare_metadata(
                        MigrationContext.configure(sync_conn), Base.metadata
                    )
                )
        finally:
            await engine.dispose()

    assert asyncio.run(diff()) == []
