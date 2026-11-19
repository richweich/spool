from collections.abc import Iterator

import pytest
from pydantic import SecretStr
from store_api.settings import Settings
from testcontainers.community.postgres import PostgresContainer

# Same image as infra/compose/compose.yaml (pinned in ADR-0001).
POSTGRES_IMAGE = "postgres:18.7-bookworm"


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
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
