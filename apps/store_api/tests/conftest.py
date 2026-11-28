import asyncio
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.docker_client import DockerClient

from store_api.app import create_app
from store_api.migrate import upgrade
from store_api.settings import Settings

# Same image as infra/compose/compose.yaml (pinned in ADR-0001).
POSTGRES_IMAGE = "postgres:18.7-bookworm"


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    try:
        DockerClient()  # connects to the Docker daemon, raises if it isn't running
        docker_running = True
    except Exception:
        docker_running = False
    if not docker_running:
        # Fail, don't skip: a silently skipped integration test looks green in CI. Failing outside
        # the except block keeps the docker SDK's traceback out of the report.
        pytest.fail(
            "Docker is not running; integration tests start Postgres in a container.",
            pytrace=False,
        )
    with PostgresContainer(
        POSTGRES_IMAGE, username="store", password="store-test", dbname="store", driver=None
    ) as container:
        yield container


@pytest.fixture
def db_settings(postgres: PostgresContainer) -> Settings:
    return Settings(
        db_host=postgres.get_container_host_ip(),
        db_port=int(postgres.get_exposed_port(5432)),
        db_password=SecretStr(postgres.password),
        cookie_secure=False,  # TestClient talks plain HTTP; Secure cookies would never be sent
    )


def run_sql(settings: Settings, sql: str) -> list[tuple[Any, ...]]:
    """Run one statement against the test database and return its rows (empty for writes)."""

    async def run() -> list[tuple[Any, ...]]:
        engine = create_async_engine(settings.database_url())
        try:
            async with engine.begin() as conn:
                result = await conn.execute(text(sql))
                return [tuple(row) for row in result] if result.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(run())


Sql = Callable[[str], list[tuple[Any, ...]]]


@pytest.fixture
def sql(db_settings: Settings) -> Sql:
    """run_sql bound to the test database, e.g. sql("SELECT count(*) FROM users")."""
    return lambda statement: run_sql(db_settings, statement)


@pytest.fixture
def client(db_settings: Settings) -> Iterator[TestClient]:
    """An app on a migrated, empty database."""
    upgrade(db_settings)
    run_sql(db_settings, "TRUNCATE users, sessions CASCADE")
    with TestClient(create_app(db_settings)) as client:
        yield client
