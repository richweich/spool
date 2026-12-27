"""Login and signup rate limits against real Postgres and Redis, and the in-memory fallback."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from test_store_api_auth import PASSWORD, signup

from store_api.app import create_app
from store_api.errors import ApiError
from store_api.ratelimit import Limit, LocalCounters, RateLimiter
from store_api.settings import Settings

pytestmark = pytest.mark.integration


def login(
    client: TestClient, password: str, email: str = "alex@example.com", ip: str = "198.51.100.7"
) -> int:
    response = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
        headers={"X-Forwarded-For": ip},
    )
    return response.status_code


def test_email_is_locked_after_five_failures_even_for_the_right_password(
    client: TestClient,
) -> None:
    signup(client)
    client.cookies.clear()
    assert [login(client, "wrong password!") for _ in range(5)] == [401] * 5
    response = client.post(
        "/api/auth/login", json={"email": "alex@example.com", "password": PASSWORD}
    )
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert 0 < int(response.headers["Retry-After"]) <= 15 * 60


def test_unknown_email_is_limited_the_same_way(client: TestClient) -> None:
    # Otherwise "429 vs 401" after five tries would reveal which emails have accounts.
    assert [login(client, "x" * 10, email="nobody@example.com") for _ in range(6)] == [401] * 5 + [
        429
    ]


def test_success_resets_the_email_counter(client: TestClient) -> None:
    signup(client)
    client.cookies.clear()
    assert [login(client, "wrong password!") for _ in range(4)] == [401] * 4
    assert login(client, PASSWORD) == 200
    client.cookies.clear()
    assert [login(client, "wrong password!") for _ in range(4)] == [401] * 4  # fresh budget


def test_one_ip_is_limited_across_many_emails(clean_state: Settings) -> None:
    settings = clean_state.model_copy(update={"login_attempts_per_ip": 3})
    with TestClient(create_app(settings)) as client:
        codes = [login(client, "x" * 10, email=f"user{i}@example.com") for i in range(4)]
        assert codes == [401, 401, 401, 429]  # credential stuffing: new email each time
        assert login(client, "x" * 10, email="other@example.com", ip="203.0.113.9") == 401


def test_rightmost_forwarded_entry_is_the_one_counted(clean_state: Settings) -> None:
    # A client can prepend anything; the load balancer's entry (rightmost) is what counts.
    settings = clean_state.model_copy(update={"login_attempts_per_ip": 2})
    with TestClient(create_app(settings)) as client:
        codes = [
            login(client, "x" * 10, email=f"u{i}@example.com", ip=f"10.0.0.{i}, 198.51.100.7")
            for i in range(3)
        ]
        assert codes == [401, 401, 429]


def test_signups_are_limited_per_ip(clean_state: Settings) -> None:
    settings = clean_state.model_copy(update={"signups_per_ip": 2})
    with TestClient(create_app(settings)) as client:
        codes = []
        for i in range(3):
            client.cookies.clear()
            response = client.post(
                "/api/auth/signup",
                json={"email": f"new{i}@example.com", "password": PASSWORD},
                headers={"X-Forwarded-For": "198.51.100.7"},
            )
            codes.append(response.status_code)
        assert codes == [201, 201, 429]


def test_login_fails_open_when_redis_is_down(client: TestClient, clean_state: Settings) -> None:
    signup(client)
    settings = clean_state.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})
    with TestClient(create_app(settings)) as no_redis:
        assert [login(no_redis, "wrong password!") for _ in range(7)] == [401] * 7  # no 429
        assert login(no_redis, PASSWORD) == 200
        metrics = no_redis.get("/metrics").text
        assert "ratelimit_unavailable_total" in metrics
        assert no_redis.get("/readyz").status_code == 200  # Redis is not part of readiness


def test_hits_counted_during_an_outage_still_count_once_redis_is_back(
    clean_state: Settings,
) -> None:
    # One process (one LocalCounters) whose Redis goes down, then comes back.
    limit = Limit("drill", max_hits=3, window_seconds=60, when_redis_down="local")
    local = LocalCounters()

    async def hits(redis_url: str, times: int) -> list[int]:
        redis = Redis.from_url(redis_url, socket_timeout=0.25, socket_connect_timeout=0.25)
        limiter, codes = RateLimiter(redis, local), list[int]()
        for _ in range(times):
            try:
                await limiter.hit(limit, "card-tester")
                codes.append(200)
            except ApiError as error:
                codes.append(error.status_code)
        await redis.aclose()
        return codes

    assert asyncio.run(hits("redis://127.0.0.1:1/0", 2)) == [200, 200]  # Redis down
    assert asyncio.run(hits(clean_state.redis_url, 2)) == [200, 429]  # not a fresh budget
