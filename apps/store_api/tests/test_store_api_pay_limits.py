"""Payment attempt limits on `POST /api/orders/{id}/pay` (ADR-0016), real Postgres and Redis.

Card testers run many stolen cards through /pay, mostly declined, so the limits count attempts,
not failures, per customer, device and IP. Each test lowers one limit and leaves the others high.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from conftest import LAMP, Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers, signup
from test_store_api_cart_api import add
from test_store_api_checkout import checkout, save_address

from store_api.app import create_app
from store_api.settings import Settings

pytestmark = pytest.mark.integration

HIGH = 100
IP = "198.51.100.7"


@pytest.fixture
def lamp(clean_state: Settings, sql: Sql) -> None:
    sql(
        "INSERT INTO products (id, slug, title, description, category, price_cents, fulfillment,"
        " image) VALUES (:id, 'lamp', 'Lamp', 'x', 'distance-lamps', 4000, 'ship', '/x.svg')",
        {"id": LAMP},
    )


def app_with(settings: Settings, **limits: Any) -> TestClient:
    defaults = {
        "pay_attempts_per_user": HIGH,
        "pay_attempts_per_device": HIGH,
        "pay_attempts_per_ip": HIGH,
    }
    return TestClient(create_app(settings.model_copy(update={**defaults, **limits})))


def new_customer(client: TestClient, email: str) -> str:
    """Sign up (on this client's device), put a lamp in the cart, save an address."""
    signup(client, email=email)
    add(client, LAMP, headers=csrf_headers(client))
    return save_address(client)


def attempt(client: TestClient, address_id: str, card: str = "fake_declined", ip: str = IP) -> Any:
    """Check out the cart and pay for it: one payment attempt, as the web app makes it."""
    order = checkout(client, address_id)
    assert order.status_code == 201, order.text
    headers = {**csrf_headers(client), "X-Forwarded-For": ip}
    return client.post(
        f"/api/orders/{order.json()['id']}/pay", json={"confirmation_token": card}, headers=headers
    )


def statuses(client: TestClient, address_id: str, times: int, ip: str = IP) -> list[int]:
    return [attempt(client, address_id, ip=ip).status_code for _ in range(times)]


@pytest.fixture
def no_redis(clean_state: Settings) -> Settings:
    return clean_state.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})


@pytest.mark.usefixtures("lamp")
def test_a_customer_is_limited_across_orders(clean_state: Settings) -> None:
    with app_with(clean_state, pay_attempts_per_user=3) as client:
        address_id = new_customer(client, "tester@example.com")
        assert statuses(client, address_id, 3) == [200, 200, 200]  # three declines
        refused = attempt(client, address_id, card="fake_visa")
        assert refused.status_code == 429
        assert refused.json()["error"]["code"] == "rate_limited"
        assert 0 < int(refused.headers["Retry-After"]) <= 60 * 60


@pytest.mark.usefixtures("lamp")
def test_a_new_account_on_the_same_device_is_still_limited(clean_state: Settings) -> None:
    with app_with(clean_state, pay_attempts_per_device=2) as client:
        assert statuses(client, new_customer(client, "first@example.com"), 2) == [200, 200]
        client.post("/api/auth/logout", headers=csrf_headers(client))
        # Same browser (the device cookie survives logout), new account.
        assert statuses(client, new_customer(client, "second@example.com"), 1) == [429]


@pytest.mark.usefixtures("lamp")
def test_one_ip_is_limited_across_devices_and_accounts(clean_state: Settings) -> None:
    with app_with(clean_state, pay_attempts_per_ip=2) as client:
        assert statuses(client, new_customer(client, "first@example.com"), 2) == [200, 200]
        client.post("/api/auth/logout", headers=csrf_headers(client))
        client.cookies.delete("spool_device")  # cleared cookies: a new device as well
        address_id = new_customer(client, "second@example.com")
        assert statuses(client, address_id, 1) == [429]
        assert statuses(client, address_id, 1, ip="203.0.113.9") == [200]  # other IPs unaffected


@pytest.mark.usefixtures("lamp")
def test_while_redis_is_down_payments_work_and_attempts_still_count(no_redis: Settings) -> None:
    with app_with(no_redis, pay_attempts_per_user=3) as client:
        address_id = new_customer(client, "tester@example.com")
        assert statuses(client, address_id, 2) == [200, 200]
        paid = attempt(client, address_id, card="fake_visa")
        assert (paid.status_code, paid.json()["status"]) == (200, "paid")  # sales go on

        add(client, LAMP, headers=csrf_headers(client))  # a fresh cart, after the paid one
        assert statuses(client, address_id, 1) == [429]  # counted in this process instead
        metrics = client.get("/metrics").text
        assert 'ratelimit_rejected_total{limit="pay_user"}' in metrics
        assert "ratelimit_unavailable_total" in metrics


@pytest.fixture
def two_clients(no_redis: Settings) -> Iterator[tuple[TestClient, TestClient]]:
    with (
        app_with(no_redis, pay_attempts_per_user=1) as one,
        app_with(no_redis, pay_attempts_per_user=1) as other,
    ):
        yield one, other


@pytest.mark.usefixtures("lamp")
def test_without_redis_each_process_counts_on_its_own(
    two_clients: tuple[TestClient, TestClient],
) -> None:
    # The cost of the fallback (ADR-0016): two API processes, two budgets for one customer.
    one, other = two_clients
    address_id = new_customer(one, "tester@example.com")
    assert statuses(one, address_id, 2) == [200, 429]
    other.cookies.update(one.cookies)  # the same browser, sent to another replica
    assert statuses(other, address_id, 1) == [200]
