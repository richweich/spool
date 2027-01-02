import asyncio
import uuid
from collections.abc import Iterator, Mapping
from typing import Any, Protocol

import pytest
import redis
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer
from testcontainers.core.docker_client import DockerClient

from payguard.common.risk import Reason, RiskDecision, RiskRequest
from store_api import app as store_app
from store_api.app import create_app
from store_api.migrate import upgrade
from store_api.risk import RiskUnavailable
from store_api.settings import Settings

# Same images as infra/compose/compose.yaml (pinned in ADR-0001 and compose).
POSTGRES_IMAGE = "postgres:18.7-bookworm"
REDIS_IMAGE = "redis:8.12.0-trixie"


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


@pytest.fixture(scope="session")
def redis_container(postgres: PostgresContainer) -> Iterator[RedisContainer]:
    # Depends on `postgres` only so its Docker check runs first and fails with a clear message.
    with RedisContainer(REDIS_IMAGE) as container:
        yield container


class FakeRisk:
    """Answers with `decision`, or raises `unavailable`; keeps every request it got."""

    def __init__(self, decision: str = "allow", unavailable: RiskUnavailable | None = None) -> None:
        self.decision = decision
        self.unavailable = unavailable
        self.requests: list[RiskRequest] = []

    async def decide(self, request: RiskRequest) -> RiskDecision:
        self.requests.append(request)
        if self.unavailable is not None:
            raise self.unavailable
        rules = [] if self.decision == "allow" else ["test_rule"]
        return RiskDecision(
            decision=self.decision,  # type: ignore[arg-type]
            score=None,
            rules_fired=rules,
            reasons=[Reason(rule=rule, detail="because") for rule in rules],
            model_version="rules/1",
            latency_ms=1,
        )

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
def payguard_allows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test app asks a PayGuard that allows: with none configured, the fallback would
    send most test orders (over $40, or buying gift cards) to review. Tests about the risk
    decision swap in their own (test_store_api_risk.use)."""
    monkeypatch.setattr(store_app, "create_risk_service", lambda settings: FakeRisk())


@pytest.fixture
def db_settings(postgres: PostgresContainer, redis_container: RedisContainer) -> Settings:
    redis_host = redis_container.get_container_host_ip()
    redis_port = redis_container.get_exposed_port(6379)
    return Settings(
        # Never the Compose Redis on localhost:6379: tests must not depend on dev state.
        redis_url=f"redis://{redis_host}:{redis_port}/0",
        # Not the store's 250 ms: a busy CI runner can stall that long, and a hit that times out
        # may have counted in Redis and is counted again locally, so a test's limit runs out one
        # early. Tests of Redis being down point at a closed port, refused at once.
        redis_timeout_seconds=5.0,
        db_host=postgres.get_container_host_ip(),
        db_port=int(postgres.get_exposed_port(5432)),
        db_password=SecretStr(postgres.password),
        identifier_hmac_key=SecretStr("test-identifier-key"),
        payment_provider="fake",
        stripe_webhook_secret=SecretStr("whsec_test"),  # webhook tests sign with it
        cookie_secure=False,  # TestClient talks plain HTTP; Secure cookies would never be sent
    )


def run_sql(
    settings: Settings, sql: str, params: Mapping[str, Any] | None = None
) -> list[tuple[Any, ...]]:
    """Run one statement against the test database and return its rows (empty for writes).
    Values go in `params` as :name binds, never into the SQL string."""

    async def run() -> list[tuple[Any, ...]]:
        engine = create_async_engine(settings.database_url())
        try:
            async with engine.begin() as conn:
                result = await conn.execute(text(sql), dict(params or {}))
                return [tuple(row) for row in result] if result.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(run())


class Sql(Protocol):
    def __call__(
        self, statement: str, params: Mapping[str, Any] | None = None, /
    ) -> list[tuple[Any, ...]]: ...


@pytest.fixture
def sql(db_settings: Settings) -> Sql:
    """run_sql bound to the test database, e.g. sql("SELECT count(*) FROM users")."""
    return lambda statement, params=None: run_sql(db_settings, statement, params)


@pytest.fixture
def clean_state(db_settings: Settings) -> Settings:
    """A migrated, empty database and an empty Redis. Returns the settings that point at them."""
    upgrade(db_settings)
    run_sql(
        db_settings,
        "TRUNCATE users, sessions, devices, login_events, orders, products, carts, cart_items,"
        " promo_codes, addresses, payments, webhook_events, idempotency_keys, emails,"
        " outbox_events CASCADE",
    )
    redis_client = redis.Redis.from_url(db_settings.redis_url)
    redis_client.flushdb()
    redis_client.close()
    return db_settings


@pytest.fixture
def client(clean_state: Settings) -> Iterator[TestClient]:
    """An app on clean state (see clean_state)."""
    with TestClient(create_app(clean_state)) as client:
        yield client


LAMP = uuid.UUID("00000000-0000-0000-0000-0000000000b1")
MUG = uuid.UUID("00000000-0000-0000-0000-0000000000b2")


@pytest.fixture
def shop(client: TestClient, sql: Sql) -> TestClient:
    """A client on clean state with two products: a $40 lamp (LAMP) and a $15 mug (MUG)."""
    for product_id, slug, price in [(LAMP, "lamp", 4000), (MUG, "mug", 1500)]:
        sql(
            "INSERT INTO products (id, slug, title, description, category, price_cents,"
            " fulfillment, image) VALUES (:id, :slug, :slug, 'x', 'distance-lamps', :price,"
            " 'ship', '/x.svg')",
            {"id": product_id, "slug": slug, "price": price},
        )
    return client
