from collections.abc import Iterator

import pytest
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.docker_client import DockerClient

from store_api.settings import Settings

# Same image as infra/compose/compose.yaml (pinned in ADR-0001).
POSTGRES_IMAGE = "postgres:18.7-bookworm"


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    try:
        DockerClient()  # connects to the Docker daemon, raises if it isn't running
    except Exception:
        # Fail, don't skip: a silently skipped integration test looks green in CI.
        pytest.fail("Docker is not running; integration tests start Postgres in a container.")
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
    )
