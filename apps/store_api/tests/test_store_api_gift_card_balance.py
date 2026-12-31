"""Checking a gift card's balance (S4): open to visitors, and to thieves with a list of codes, so
limited and recorded. Real Postgres and Redis, on the flower tests' fixed clock."""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers
from test_store_api_flowers import FRIDAY, FixedClock, florist
from test_store_api_gift_cards import shop
from test_store_api_pay import pay
from test_store_api_redemption import address, card_id, checkout, code, quote, sam

from store_api.app import create_app
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = ["address", "card_id", "code", "florist", "sam", "shop"]
pytestmark = pytest.mark.integration

WRONG = "SPOOL-2222-2222-2222-2222"


@pytest.fixture
def visitor(clean_state: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(clean_state, clock=FixedClock())) as client:
        yield client


def check(client: TestClient, code: str) -> Any:
    return client.post("/api/gift-cards/balance", json={"code": code}, headers=csrf_headers(client))


def lookups(sql: Sql) -> list[tuple[str, uuid.UUID | None, bool]]:
    return sql(
        "SELECT source, gift_card_id, user_id IS NOT NULL FROM gift_card_lookups ORDER BY id"
    )


def test_a_visitor_sees_what_the_card_is_worth(
    visitor: TestClient, code: str, card_id: uuid.UUID, sql: Sql
) -> None:
    shown = visitor.post("/api/gift-cards/balance", json={"code": code.lower()})  # no session

    assert shown.status_code == 200, shown.text
    assert shown.json() == {"code_last4": code[-4:], "balance_cents": 5000, "held_cents": 0}
    assert lookups(sql) == [("balance", card_id, False)]
    assert sql("SELECT event_time FROM gift_card_lookups") == [(FRIDAY,)]


def test_money_held_by_an_unpaid_order_is_shown_as_held(
    sam: TestClient, address: str, code: str
) -> None:
    order_id = checkout(sam, address, code).json()["id"]
    held = check(sam, code).json()
    assert (held["balance_cents"], held["held_cents"]) == (0, 5000)

    pay(sam, order_id)
    spent = check(sam, code).json()
    assert (spent["balance_cents"], spent["held_cents"]) == (0, 0)


def test_a_wrong_code_is_recorded_without_what_was_typed(visitor: TestClient, sql: Sql) -> None:
    wrong = visitor.post("/api/gift-cards/balance", json={"code": WRONG})

    assert wrong.status_code == 400
    assert wrong.json()["error"]["code"] == "gift_card_invalid"
    assert lookups(sql) == [("balance", None, False)]
    assert sql("SELECT count(*) FROM gift_card_lookups l WHERE l::text LIKE '%2222%'") == [(0,)]


def test_a_wrong_code_at_checkout_is_recorded_too_but_a_right_one_isnt(
    sam: TestClient, address: str, code: str, sql: Sql
) -> None:
    quote(sam, address, code)
    quote(sam, address, WRONG)
    assert lookups(sql) == [("checkout", None, True)]


def test_right_codes_run_out_too(
    visitor: TestClient, code: str, sql: Sql, db_settings: Settings
) -> None:
    """A thief with a list of stolen codes makes no mistakes, so counting only mistakes would
    let them check the whole list."""
    allowed = db_settings.gift_card_checks_per_device
    for _ in range(allowed):
        assert visitor.post("/api/gift-cards/balance", json={"code": code}).status_code == 200

    refused = visitor.post("/api/gift-cards/balance", json={"code": code})

    assert refused.status_code == 429
    assert int(refused.headers["Retry-After"]) > 0
    assert len(lookups(sql)) == allowed  # a refused one costs no write


def test_clearing_cookies_doesnt_help_forever(
    visitor: TestClient, code: str, db_settings: Settings
) -> None:
    for _ in range(db_settings.gift_card_checks_per_ip):
        visitor.cookies.clear()  # a new device every time
        assert visitor.post("/api/gift-cards/balance", json={"code": code}).status_code == 200
    visitor.cookies.clear()
    assert visitor.post("/api/gift-cards/balance", json={"code": code}).status_code == 429


def test_checking_often_doesnt_stop_a_customer_from_paying(
    sam: TestClient, address: str, code: str, db_settings: Settings
) -> None:
    for _ in range(db_settings.gift_card_checks_per_device + 1):
        last = check(sam, code)
    assert last.status_code == 429
    assert checkout(sam, address, code).status_code == 201


def test_wrong_codes_count_together_wherever_they_are_typed(
    sam: TestClient, address: str, code: str, db_settings: Settings
) -> None:
    for attempt in range(db_settings.gift_card_failures_per_device):
        refused = check(sam, WRONG) if attempt % 2 else quote(sam, address, WRONG)
        assert refused.status_code == 400
    assert quote(sam, address, WRONG).status_code == 429
