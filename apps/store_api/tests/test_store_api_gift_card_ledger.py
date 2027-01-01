"""The gift card ledger (S4): the balance is the sum of entries that never change. Real
Postgres; entries are written directly, since reserving and spending come with redemption."""

import asyncio
import uuid

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_emails import FakeMailer, send_emails
from test_store_api_flowers import FRIDAY, florist
from test_store_api_gift_cards import CARD_50, buy, put_in_cart, shop
from test_store_api_webhooks import Clock

from store_api.db import create_engine, create_sessionmaker
from store_api.gift_card_ledger import balance_cents
from store_api.settings import Settings

__all__ = ["florist", "shop"]  # fixtures, imported so pytest finds them here too
pytestmark = pytest.mark.integration


def balance(settings: Settings, card_id: uuid.UUID) -> int:
    async def read() -> int:
        engine = create_engine(settings)
        try:
            async with create_sessionmaker(engine, settings)() as db:
                return await balance_cents(db, card_id)
        finally:
            await engine.dispose()

    return asyncio.run(read())


@pytest.fixture
def card(shop: TestClient, sql: Sql, db_settings: Settings) -> uuid.UUID:
    """A $50 card, paid for and emailed."""
    put_in_cart(shop, CARD_50)
    buy(shop)
    send_emails(db_settings, FakeMailer(), Clock(FRIDAY))
    [(card_id,)] = sql("SELECT id FROM gift_cards")
    return uuid.UUID(str(card_id))


def enter(sql: Sql, card_id: uuid.UUID, kind: str, cents: int) -> None:
    order = "(SELECT id FROM orders LIMIT 1)" if kind in ("reserve", "release", "spend") else "NULL"
    sql(
        "INSERT INTO gift_card_ledger (gift_card_id, order_id, kind, amount_cents, at)"  # noqa: S608
        f" VALUES (:card, {order}, :kind, :cents, now())",
        {"card": card_id, "kind": kind, "cents": cents},
    )


def test_a_card_is_worth_nothing_until_its_code_is_sent(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    buy(shop, send_on="2027-02-14")
    [(card_id,)] = sql("SELECT id FROM gift_cards")
    assert balance(db_settings, card_id) == 0


def test_issuing_opens_the_ledger_with_the_full_value(
    card: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    assert sql("SELECT gift_card_id, kind, amount_cents, at FROM gift_card_ledger") == [
        (card, "issue", 5000, FRIDAY)
    ]
    assert balance(db_settings, card) == 5000


def test_the_balance_is_the_sum_of_the_entries(
    card: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    for kind, cents, left in [
        ("reserve", -3000, 2000),  # held for an order...
        ("release", 3000, 5000),  # ...which failed
        ("reserve", -3000, 2000),
        ("release", 3000, 5000),  # the next one is paid: the hold ends and the money is spent,
        ("spend", -3000, 2000),  # in one transaction, so nobody sees 5000 in between
        ("void", -2000, 0),
    ]:
        enter(sql, card, kind, cents)
        assert balance(db_settings, card) == left


@pytest.mark.parametrize(
    "change", ["UPDATE gift_card_ledger SET at = at", "DELETE FROM gift_card_ledger"]
)
def test_an_entry_can_never_be_changed_or_removed(card: uuid.UUID, sql: Sql, change: str) -> None:
    with pytest.raises(Exception, match="append-only"):
        sql(change)


@pytest.mark.parametrize(
    ("kind", "cents"),
    [("issue", -1), ("release", -1), ("reserve", 1), ("spend", 1), ("void", 1), ("spend", 0)],
)
def test_the_sign_must_match_the_kind(card: uuid.UUID, sql: Sql, kind: str, cents: int) -> None:
    with pytest.raises(Exception, match="gift_card_ledger_sign_matches_kind"):
        enter(sql, card, kind, cents)


def test_a_card_is_issued_once(card: uuid.UUID, sql: Sql) -> None:
    with pytest.raises(Exception, match="gift_card_ledger_issued_once"):
        enter(sql, card, "issue", 5000)


def test_money_moves_for_an_order_or_not_at_all(card: uuid.UUID, sql: Sql) -> None:
    with pytest.raises(Exception, match="gift_card_ledger_order_when_paying"):
        sql(
            "INSERT INTO gift_card_ledger (gift_card_id, kind, amount_cents, at)"
            " VALUES (:card, 'spend', -100, now())",
            {"card": card},
        )
