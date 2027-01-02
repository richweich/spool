"""The decision service against a real Redis: velocity windows on event time, retries counted
once, and `POST /decide` end to end."""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import timedelta

import pytest
import redis
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from risk_requests import NOON, h, make_request
from testcontainers.community.redis import RedisContainer

from payguard.common.risk import RiskDecision, RiskRequest
from payguard.serving import history
from payguard.serving.app import create_app
from payguard.serving.rules import History
from payguard.serving.settings import Settings

pytestmark = pytest.mark.integration

REDIS_IMAGE = "redis:8.12.0-trixie"  # as infra/compose/compose.yaml
JSON = {"Content-Type": "application/json"}


@pytest.fixture(scope="module")
def redis_url() -> Iterator[str]:
    with RedisContainer(REDIS_IMAGE) as container:
        host, port = container.get_container_host_ip(), container.get_exposed_port(6379)
        yield f"redis://{host}:{port}/1"


@pytest.fixture(autouse=True)
def empty_redis(redis_url: str) -> None:
    """Nothing seen yet, and the blocklist copy loaded and empty, as the sync leaves it."""
    client = redis.Redis.from_url(redis_url)
    client.flushdb()
    client.set(history.BLOCKLIST_READY_KEY, "1")


def seen(redis_url: str, *requests: RiskRequest) -> History:
    """Send each request through the history; what the last one saw."""

    async def run() -> History:
        client = Redis.from_url(redis_url)
        try:
            result = History()
            for request in requests:
                result = await history.record_and_read(client, request)
            return result
        finally:
            await client.aclose()

    return asyncio.run(run())


def test_a_request_counts_in_its_own_history(redis_url: str) -> None:
    result = seen(redis_url, make_request())
    assert result == History(
        card_attempts_1h=1, users_per_card_24h=1, cards_per_device_1h=1, users_per_address_30d=1
    )


def test_a_retry_with_the_same_request_id_counts_once(redis_url: str) -> None:
    request_id = uuid.uuid4()
    result = seen(redis_url, *(make_request(request_id=request_id) for _ in range(3)))
    assert result.card_attempts_1h == 1


def test_distinct_things_are_counted_not_attempts(redis_url: str) -> None:
    result = seen(
        redis_url,
        make_request(card="card-1"),
        make_request(card="card-1"),  # the same card again: still one card on the device
        make_request(card="card-2"),
        make_request(card="card-2", user="user-2"),
    )
    assert result.cards_per_device_1h == 2
    assert result.users_per_card_24h == 2  # card-2: user-1 and user-2
    assert result.card_attempts_1h == 2  # card-2 twice


def test_windows_run_on_event_time(redis_url: str) -> None:
    result = seen(
        redis_url,
        make_request(card="old", at=NOON - timedelta(minutes=61)),
        make_request(card="recent", at=NOON - timedelta(minutes=59)),
        make_request(card="now", at=NOON),
    )
    assert result.cards_per_device_1h == 2  # the 61-minute-old card is outside the hour


def test_a_replayed_request_sees_only_what_came_before_it(redis_url: str) -> None:
    result = seen(
        redis_url,
        make_request(card="later", at=NOON + timedelta(minutes=10)),
        make_request(card="earlier", at=NOON),
    )
    assert result.cards_per_device_1h == 1  # not the card from 10 minutes in its future


def test_gift_card_amounts_add_up_over_a_day(redis_url: str) -> None:
    result = seen(
        redis_url,
        make_request(gift_card_cents_bought=5_000, at=NOON - timedelta(hours=25)),
        make_request(gift_card_cents_bought=6_000, at=NOON - timedelta(hours=2)),
        make_request(gift_card_cents_bought=7_000, at=NOON),
    )
    assert result.gift_card_cents_by_user_24h == 13_000


def test_the_blocklist_is_checked(redis_url: str) -> None:
    redis.Redis.from_url(redis_url).sadd(history.blocklist_key("device"), h("device-1"))
    assert seen(redis_url, make_request()).blocklisted == {"device"}
    assert seen(redis_url, make_request(device="device-2")).blocklisted == frozenset()


def test_an_order_with_no_card_and_no_address_counts_nothing(redis_url: str) -> None:
    assert seen(redis_url, make_request(card=None, address=None)) == History()


def decide(client: TestClient, request: RiskRequest) -> RiskDecision:
    response = client.post("/decide", content=request.model_dump_json(), headers=JSON)
    assert response.status_code == 200, response.text
    return RiskDecision.model_validate(response.json())


def test_card_testing_end_to_end(redis_url: str) -> None:
    with TestClient(create_app(Settings(redis_url=redis_url))) as client:
        decisions = [
            decide(client, make_request(card=f"card-{n}", at=NOON + timedelta(minutes=n)))
            for n in range(4)
        ]
        assert [d.decision for d in decisions] == ["allow", "allow", "allow", "block"]
        assert decisions[-1].rules_fired == ["card_testing"]
        assert decisions[-1].model_version == "rules/1"
        assert decisions[-1].score is None
        assert client.get("/readyz").status_code == 200
        metrics = client.get("/metrics").text
        assert 'payguard_decisions_total{decision="block"} ' in metrics


def test_without_redis_it_answers_503_fast_so_the_store_falls_back() -> None:
    settings = Settings(redis_url="redis://127.0.0.1:1/1")  # nothing listens on port 1
    with TestClient(create_app(settings)) as client:
        response = client.post("/decide", content=make_request().model_dump_json(), headers=JSON)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "unavailable"
        assert client.get("/readyz").status_code == 503
        assert client.get("/healthz").status_code == 200  # alive, just not ready


def test_until_the_blocklist_is_loaded_it_answers_503_so_the_store_falls_back(
    redis_url: str,
) -> None:
    """Redis came back empty: deciding now would let blocked cards through unannounced."""
    redis.Redis.from_url(redis_url).delete(history.BLOCKLIST_READY_KEY)
    with TestClient(create_app(Settings(redis_url=redis_url))) as client:
        response = client.post("/decide", content=make_request().model_dump_json(), headers=JSON)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "blocklist_not_loaded"
        assert client.get("/readyz").json() == {
            "status": "unavailable", "redis": "ok", "blocklist": "loading"
        }  # fmt: skip
        metrics = client.get("/metrics").text
        assert 'payguard_decide_unavailable_total{reason="blocklist"} ' in metrics


def test_a_blocked_hash_can_be_looked_up(redis_url: str) -> None:
    redis.Redis.from_url(redis_url).sadd(history.blocklist_key("user"), h("user-1"))
    with TestClient(create_app(Settings(redis_url=redis_url))) as client:
        assert client.get(f"/blocklist/user/{h('user-1')}").json() == {"blocked": True}
        assert client.get(f"/blocklist/card/{h('user-1')}").json() == {"blocked": False}
        assert client.get("/blocklist/user/someone@example.com").status_code == 422
        assert client.get(f"/blocklist/email/{h('user-1')}").status_code == 422


def test_a_bad_request_is_refused(redis_url: str) -> None:
    with TestClient(create_app(Settings(redis_url=redis_url))) as client:
        assert client.post("/decide", json={"schema_version": 1}).status_code == 422
