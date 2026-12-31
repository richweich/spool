"""Voiding a gift card (S4) and what every admin endpoint shares: the role check and the audit
log. Real Postgres, on the flower tests' fixed clock."""

import asyncio
import uuid
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from email.message import EmailMessage
from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_store_api_auth import csrf_headers, signup
from test_store_api_emails import FakeMailer
from test_store_api_flowers import FRIDAY, FixedClock, florist
from test_store_api_gift_card_ledger import balance
from test_store_api_gift_cards import CARD_50, SAM, buy, gift_emails, put_in_cart, shop
from test_store_api_gift_cards import checkout as buy_card
from test_store_api_redemption import (
    address,
    card_id,
    checkout,
    code,
    entries,
    pay_without_card,
    quote,
    sam,
)

from store_api.app import create_app
from store_api.db import create_engine, create_sessionmaker
from store_api.gift_card_ledger import reserve
from store_api.make_admin import make_admin
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = ["address", "card_id", "code", "florist", "sam", "shop"]
pytestmark = pytest.mark.integration

ADMIN = "admin@example.com"


def promote(settings: Settings, email: str) -> bool:
    async def run() -> bool:
        engine = create_engine(settings)
        try:
            async with create_sessionmaker(engine)() as db:
                return await make_admin(db, email)
        finally:
            await engine.dispose()

    return asyncio.run(run())


@pytest.fixture
def admin(shop: TestClient, clean_state: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(clean_state, clock=FixedClock())) as client:
        signup(client, email=ADMIN)
        assert promote(clean_state, ADMIN)
        yield client


def void(client: TestClient, gift_card_id: uuid.UUID, note: str = "Reported stolen") -> Any:
    return client.post(
        f"/api/admin/gift-cards/{gift_card_id}/void",
        json={"note": note},
        headers=csrf_headers(client),
    )


def audit(sql: Sql) -> list[tuple[Any, ...]]:
    return sql(
        "SELECT u.email, a.action, a.target_id, a.note, a.at FROM audit_log a"
        " JOIN users u ON u.id = a.actor_id ORDER BY a.id"
    )


def test_voiding_takes_what_is_left_and_says_who_did_it(
    admin: TestClient, card_id: uuid.UUID, sam: TestClient, code: str, address: str, sql: Sql
) -> None:
    sql("UPDATE products SET price_cents = 1200 WHERE slug = 'lamp'")  # $30 with shipping
    order_id = checkout(sam, address, code).json()["id"]
    assert pay_without_card(sam, order_id).json()["status"] == "paid"

    voided = void(admin, card_id, "  Reported stolen ")

    assert voided.status_code == 200, voided.text
    assert voided.json()["voided_cents"] == 2000
    assert voided.json()["gift_card"]["balance_cents"] == 0
    assert entries(sql) == [
        ("reserve", -3000),
        ("release", 3000),
        ("spend", -3000),  # what was bought stays bought
        ("void", -2000),
    ]
    assert audit(sql) == [(ADMIN, "gift_card.void", card_id, "Reported stolen", FRIDAY)]


def test_a_voided_card_pays_for_nothing(
    admin: TestClient, card_id: uuid.UUID, sam: TestClient, code: str, address: str
) -> None:
    assert void(admin, card_id).status_code == 200
    assert quote(sam, address, code).json()["error"]["code"] == "gift_card_empty"


def test_a_second_void_changes_nothing_and_isnt_logged(
    admin: TestClient, card_id: uuid.UUID, sql: Sql
) -> None:
    void(admin, card_id)
    again = void(admin, card_id)
    assert (again.status_code, again.json()["error"]["code"]) == (409, "nothing_to_void")
    assert entries(sql) == [("void", -5000)]
    assert len(audit(sql)) == 1


def test_a_card_voided_before_its_day_is_never_sent(
    admin: TestClient, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    buy(shop, send_on="2027-02-14")
    [(scheduled,)] = sql("SELECT id FROM gift_cards")

    voided = void(admin, scheduled).json()
    assert (voided["voided_cents"], voided["gift_card"]["status"]) == (5000, "canceled")

    valentines = FRIDAY.replace(month=2, day=14)
    assert gift_emails(db_settings, FakeMailer(), valentines) == []
    assert sql("SELECT status, sent_at FROM emails WHERE kind = 'gift_card'") == [
        ("canceled", None)
    ]
    assert sql("SELECT count(*) FROM gift_card_ledger") == [(0,)]


def test_a_card_whose_order_isnt_paid_has_nothing_to_void(
    admin: TestClient, shop: TestClient, sql: Sql
) -> None:
    put_in_cart(shop, CARD_50)
    assert buy_card(shop, gift_cards=SAM).status_code == 201
    [(pending,)] = sql("SELECT id FROM gift_cards")
    assert void(admin, pending).json()["error"]["code"] == "nothing_to_void"
    assert sql("SELECT status FROM gift_cards") == [("pending",)]


def test_voiding_while_the_email_goes_out_waits_and_still_takes_the_money(
    admin: TestClient, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    """Without the worker's lock, the void cancels the card and `issue` then overwrites that:
    a code that works, on a card the admin was told is void."""
    put_in_cart(shop, CARD_50)
    buy(shop)
    [(sending,)] = sql("SELECT id FROM gift_cards")
    voids: list[Future[Any]] = []

    with ThreadPoolExecutor(1) as pool:

        class SlowMailer(FakeMailer):
            async def send(self, message: EmailMessage) -> None:
                if "gift card" in str(message["Subject"]):
                    voids.append(pool.submit(void, admin, sending))
                    await asyncio.sleep(1)  # plenty for a void that doesn't wait
                    assert not voids[0].done()
                await super().send(message)

        assert len(gift_emails(db_settings, SlowMailer(), FRIDAY)) == 1
        answer = voids[0].result(timeout=10)

    assert answer.json()["voided_cents"] == 5000
    assert sql("SELECT status FROM gift_cards") == [("issued",)]
    assert balance(db_settings, sending) == 0


def test_a_void_waits_for_an_order_that_is_reserving_and_takes_only_the_rest(
    admin: TestClient, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    """Without the lock, the void reads $50 while $30 of it is being reserved: -$30."""
    [(other_order,)] = sql("SELECT id FROM orders")

    async def race() -> Any:
        engine = create_engine(db_settings)
        try:
            async with create_sessionmaker(engine)() as db, engine.connect() as watcher:
                await reserve(db, card_id, other_order, 3000, FRIDAY)
                await db.flush()  # not committed: a void that doesn't wait still reads $50
                voiding = asyncio.create_task(asyncio.to_thread(void, admin, card_id))
                waiting = text("SELECT count(*) FROM pg_locks WHERE NOT granted")
                async with asyncio.timeout(20):
                    while not await watcher.scalar(waiting):
                        assert not voiding.done(), "the void didn't wait for the card's lock"
                        await asyncio.sleep(0.02)
                await db.commit()
                return await voiding
        finally:
            await engine.dispose()

    assert asyncio.run(race()).json()["voided_cents"] == 2000
    assert balance(db_settings, card_id) == 0


def test_the_search_finds_a_card_by_its_last_four(
    admin: TestClient, card_id: uuid.UUID, code: str
) -> None:
    last4 = code[-4:]
    [found] = admin.get("/api/admin/gift-cards", params={"last4": last4.lower()}).json()
    assert (found["id"], found["code_last4"]) == (str(card_id), last4)
    assert (found["balance_cents"], found["held_cents"]) == (5000, 0)
    assert "code_hash" not in found
    assert admin.get("/api/admin/gift-cards", params={"last4": "0000"}).json() == []
    assert admin.get("/api/admin/gift-cards", params={"status": "scheduled"}).json() == []
    assert len(admin.get("/api/admin/gift-cards", params={"status": "issued"}).json()) == 1


def test_every_admin_endpoint_refuses_customers_and_visitors(
    admin: TestClient, sam: TestClient, card_id: uuid.UUID, clean_state: Settings, sql: Sql
) -> None:
    """Read from the app's own routes, so an endpoint added later is covered too."""
    paths = admin.get("/openapi.json").json()["paths"]
    routes = [
        (method, path.replace("{gift_card_id}", str(card_id)))
        for path, methods in paths.items()
        if path.startswith("/api/admin")
        for method in methods
    ]
    assert len(routes) >= 2
    with TestClient(create_app(clean_state, clock=FixedClock())) as visitor:
        for client, headers, status, error in [
            (visitor, {}, 401, "not_authenticated"),  # no session, so no CSRF token either
            (sam, csrf_headers(sam), 403, "admin_only"),
        ]:
            for method, path in routes:
                answer = client.request(method, path, headers=headers, json={})
                assert (answer.status_code, answer.json()["error"]["code"]) == (status, error)
    assert entries(sql) == []


def test_a_customer_cant_sign_up_as_an_admin(admin: TestClient, clean_state: Settings) -> None:
    with TestClient(create_app(clean_state, clock=FixedClock())) as client:
        body = {"email": "eve@example.com", "password": "correct horse", "role": "admin"}
        answer = client.post("/api/auth/signup", json=body)
        assert answer.json()["role"] == "customer"


def test_losing_the_role_works_at_once(admin: TestClient, sql: Sql) -> None:
    assert admin.get("/api/admin/gift-cards").status_code == 200
    sql("UPDATE users SET role = 'customer' WHERE email = :email", {"email": ADMIN})
    assert admin.get("/api/admin/gift-cards").status_code == 403


def test_only_an_existing_account_can_become_an_admin(clean_state: Settings) -> None:
    assert not promote(clean_state, "nobody@example.com")


@pytest.mark.parametrize("note", ["", "   ", "x" * 501])
def test_a_void_needs_a_reason(admin: TestClient, card_id: uuid.UUID, sql: Sql, note: str) -> None:
    assert void(admin, card_id, note).status_code == 422
    assert entries(sql) == []


@pytest.mark.parametrize("change", ["UPDATE audit_log SET note = 'x'", "DELETE FROM audit_log"])
def test_the_audit_log_cant_be_changed(
    admin: TestClient, card_id: uuid.UUID, sql: Sql, change: str
) -> None:
    void(admin, card_id)
    with pytest.raises(Exception, match="audit_log is append-only"):
        sql(change)
