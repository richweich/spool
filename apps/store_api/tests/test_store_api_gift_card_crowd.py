"""A crowd with one gift card code (S4 drill). Every shopper has their own account and their own
store-api, like replicas behind a load balancer, on one real Postgres. Whatever they do at the same
moment, the card never pays out more than it is worth."""

import threading
import time
import uuid
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from typing import Any

import pytest
from conftest import LAMP, Sql
from fastapi.testclient import TestClient
from test_store_api_abandoned import HOUR, sweep
from test_store_api_auth import csrf_headers, signup
from test_store_api_checkout import save_address
from test_store_api_flowers import FRIDAY, GERMANY, FixedClock, florist
from test_store_api_gift_card_ledger import balance
from test_store_api_gift_cards import put_in_cart, shop
from test_store_api_pay import pay
from test_store_api_redemption import card_id, code, quote

from store_api.app import create_app
from store_api.payments import FakeProvider
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = ["card_id", "code", "florist", "shop"]
pytestmark = pytest.mark.integration

CROWD = 10
FAILED_ORDERS = 4  # each shopper, before the crowd starts to pay


@pytest.fixture
def crowd(code: str, clean_state: Settings) -> Iterator[list[tuple[TestClient, str]]]:
    """Shoppers with a $58 order in the cart, and the address it goes to."""
    limits = (
        "signups_per_ip",
        "pay_attempts_per_ip",
        "pay_attempts_per_user",
        "pay_attempts_per_device",
    )
    settings = clean_state.model_copy(update=dict.fromkeys(limits, 10_000))
    with ExitStack() as stack:
        shoppers = []
        for number in range(CROWD):
            app = create_app(settings, clock=FixedClock())
            client = stack.enter_context(TestClient(app))
            signup(client, email=f"shopper{number}@example.com")
            put_in_cart(client, LAMP)
            shoppers.append((client, save_address(client, GERMANY)))
        yield shoppers


def place(
    client: TestClient, address_id: str, code: str, start: threading.Barrier | None = None
) -> dict[str, Any]:
    """Quote, then place the order with what the quote said. The order, or `{"error": ...}`."""
    shown: dict[str, Any] = quote(client, address_id, code).json()
    if "error" in shown:
        return shown
    order = {
        "address_id": address_id,
        "expected_total_cents": shown["total_cents"],
        "pay_with_gift_card": {
            "code": code,
            "expected_cents": shown["gift_card"]["amount_cents"],
        },
    }
    headers = csrf_headers(client)
    if start is not None:
        start.wait()  # everyone has seen the full balance by now
    answer: dict[str, Any] = client.post("/api/cart/checkout", json=order, headers=headers).json()
    return answer


def lowest_balance(sql: Sql) -> int:
    """The least the card was ever worth, entry by entry."""
    [(lowest,)] = sql(
        "SELECT min(so_far) FROM (SELECT sum(amount_cents) OVER"
        " (PARTITION BY gift_card_id ORDER BY id) AS so_far FROM gift_card_ledger) AS running"
    )
    return int(lowest)


def test_ten_shoppers_place_their_order_with_one_code_at_the_same_moment(
    crowd: list[tuple[TestClient, str]],
    code: str,
    card_id: uuid.UUID,
    sql: Sql,
    db_settings: Settings,
) -> None:
    start = threading.Barrier(CROWD)

    def at_once(client: TestClient, address_id: str) -> str:
        answer = place(client, address_id, code, start)
        return str(answer["error"]["code"]) if "error" in answer else "placed"

    with ThreadPoolExecutor(CROWD) as pool:
        answers = Counter(pool.map(lambda shopper: at_once(*shopper), crowd))

    assert lowest_balance(sql) == 0
    assert balance(db_settings, card_id) == 0
    assert answers["placed"] == 1
    assert answers.total() == CROWD


def test_a_card_adds_up_after_payments_declines_and_abandoned_orders_at_once(
    crowd: list[tuple[TestClient, str]],
    code: str,
    card_id: uuid.UUID,
    sql: Sql,
    db_settings: Settings,
) -> None:
    """Holds are taken, spent and given back at the same time, by the shoppers and by the worker.
    Orders are $30, so the $50 card covers one completely and part of a second."""
    sql("UPDATE products SET price_cents = 1200 WHERE slug = 'lamp'")  # and $18 shipping
    give_up = time.monotonic() + 60
    everyone_failed = threading.Barrier(CROWD)
    paying, stop = threading.Event(), threading.Event()

    def spent() -> int:
        [(cents,)] = sql(
            "SELECT coalesce(-sum(amount_cents), 0) FROM gift_card_ledger WHERE kind = 'spend'"
        )
        return int(cents)

    def try_to_order(client: TestClient, address_id: str) -> dict[str, Any] | None:
        assert time.monotonic() < give_up, f"stuck with {spent()} spent"
        order = place(client, address_id, code)
        return None if "error" in order else order  # others hold the money right now

    def shopping(client: TestClient, address_id: str) -> None:
        failed = 0
        while failed < FAILED_ORDERS:
            if order := try_to_order(client, address_id):
                failed += 1
                if order["card_amount_cents"] > 0:
                    pay(client, order["id"], "fake_declined")
                # Else abandoned: covered completely, never paid, the worker's to end.
        everyone_failed.wait(timeout=60)
        paying.set()
        while spent() < 5000:
            if order := try_to_order(client, address_id):
                pay(client, order["id"], "fake_visa")  # unless the worker ends it first

    def worker() -> None:
        """Ends every unpaid order, also one whose shopper is about to pay it. That race is the
        point, but on a slow machine the worker could win it every time, so once the shoppers
        pay for real it sweeps less and less often: a payment always gets through in the end."""
        pause = 0.05
        while not stop.wait(pause):
            if paying.is_set():
                pause *= 1.5
            sweep(db_settings, FakeProvider(), FRIDAY + HOUR, limit=1000)

    with ThreadPoolExecutor(CROWD + 1) as pool:
        sweeping = pool.submit(worker)
        try:
            for shopper in [pool.submit(shopping, *shopper) for shopper in crowd]:
                shopper.result()
        finally:
            stop.set()
        sweeping.result()
    sweep(db_settings, FakeProvider(), FRIDAY + HOUR, limit=1000)

    assert lowest_balance(sql) == 0
    assert balance(db_settings, card_id) == 0
    assert spent() == 5000
    assert sql("SELECT sum(gift_card_cents) FROM orders WHERE status = 'paid'") == [(5000,)]
    kinds = dict(sql("SELECT kind, count(*) FROM gift_card_ledger GROUP BY kind"))
    assert kinds["reserve"] == kinds["release"] >= CROWD * FAILED_ORDERS  # every hold ended, once
