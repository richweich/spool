"""Real Postgres in a container: readiness follows the migration state."""

import pytest
from fastapi.testclient import TestClient

from store_api.app import create_app
from store_api.migrate import upgrade
from store_api.settings import Settings

pytestmark = pytest.mark.integration


def test_ready_only_after_migrations_reach_head(db_settings: Settings) -> None:
    with TestClient(create_app(db_settings)) as client:
        before = client.get("/readyz")
        assert before.status_code == 503
        assert before.json()["reason"] == "migrations"  # reachable, but never migrated

        upgrade(db_settings)
        assert client.get("/readyz").json() == {"status": "ok"}

        upgrade(db_settings)  # re-running is a no-op: migrations are idempotent at head
        assert client.get("/readyz").status_code == 200
