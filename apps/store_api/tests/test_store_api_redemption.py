"""Paying with a gift card (S4, ADR-0023): the quote shows what a code covers, checkout reserves
it with the order, and the order's end spends it or gives it back. Real Postgres, on the flower
tests' fixed clock. The lock itself is tested in test_store_api_gift_card_reservation.py."""

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from conftest import LAMP, FakeRisk, Sql
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from test_store_api_abandoned import HOUR, outcomes, sweep
from test_store_api_auth import csrf_headers, signup
from test_store_api_checkout import save_address
from test_store_api_emails import FakeMailer, body, send_emails
from test_store_api_flowers import FRIDAY, GERMANY, FixedClock, florist
from test_store_api_gift_card_ledger import balance
from test_store_api_gift_cards import (
    CARD_50,
    SAM,
    buy,
    code_in,
    gift_emails,
    put_in_cart,
    shop,
)
from test_store_api_pay import pay, provider
from test_store_api_webhooks import Clock, intent_event, send, work

from store_api.app import create_app
from store_api.db import create_engine, create_sessionmaker
from store_api.gift_card_ledger import release, reserve
from store_api.settings import Settings

__all__ = ["florist", "shop"]  # fixtures, imported so pytest finds them here too
pytestmark = pytest.mark.integration

LAMP_TO_GERMANY = 4000 + 1800


@pytest.fixture
def code(shop: TestClient, db_settings: Settings) -> str:
    """The code of a $50 card, as it arrived in Sam's inbox."""
    put_in_cart(shop, CARD_50)
    buy(shop)
    [message] = gift_emails(db_settings, FakeMailer(), FRIDAY)
    return code_in(message)


@pytest.fixture
def card_id(code: str, sql: Sql) -> uuid.UUID:
    [(found,)] = sql("SELECT id FROM gift_cards")
    return uuid.UUID(str(found))


@pytest.fixture
def sam(code: str, clean_state: Settings) -> Iterator[TestClient]:
    """The recipient, on their own account, with the $40 lamp in the cart ($58 with shipping)."""
    with TestClient(create_app(clean_state, clock=FixedClock())) as client:
        signup(client, email="sam@example.com")
        put_in_cart(client, LAMP)
        yield client


@pytest.fixture
def address(sam: TestClient) -> str:
    return save_address(sam, GERMANY)


def quote(client: TestClient, address_id: str | None, code: str | None) -> Any:
    return client.post(
        "/api/cart/quote",
        json={"address_id": address_id, "gift_card_code": code},
        headers=csrf_headers(client),
    )


def checkout(
    client: TestClient, address_id: str | None, code: str, expected: int | None = None
) -> Any:
    """Place the order as the page would: with the numbers from a fresh quote."""
    shown = quote(client, address_id, code).json()
    return client.post(
        "/api/cart/checkout",
        json={
            "address_id": address_id,
            "expected_total_cents": shown["total_cents"],
            "pay_with_gift_card": {
                "code": code,
                "expected_cents": expected or shown["gift_card"]["amount_cents"],
            },
        },
        headers=csrf_headers(client),
    )


def pay_without_card(client: TestClient, order_id: str, key: str | None = None) -> Any:
    headers = csrf_headers(client) | ({"Idempotency-Key": key} if key else {})
    return client.post(f"/api/orders/{order_id}/pay", json={}, headers=headers)


def entries(sql: Sql) -> list[tuple[str, int]]:
    """What happened to the card after it was issued."""
    return sql("SELECT kind, amount_cents FROM gift_card_ledger WHERE kind <> 'issue' ORDER BY id")


def test_the_quote_shows_what_the_card_covers_and_holds_nothing(
    sam: TestClient, address: str, code: str, sql: Sql
) -> None:
    shown = quote(sam, address, code.lower().replace("-", " "))  # as typed by hand

    assert shown.status_code == 200, shown.text
    numbers = {k: shown.json()[k] for k in ("total_cents", "gift_card", "card_amount_cents")}
    assert numbers == {
        "total_cents": LAMP_TO_GERMANY,
        "gift_card": {"code_last4": code[-4:], "amount_cents": 5000, "left_cents": 0},
        "card_amount_cents": 800,
    }
    assert entries(sql) == []


def test_a_gift_card_pays_part_and_the_payment_card_the_rest(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    order = checkout(sam, address, code).json()
    assert (order["total_cents"], order["gift_card_cents"], order["card_amount_cents"]) == (
        LAMP_TO_GERMANY,
        5000,
        800,
    )
    assert entries(sql) == [("reserve", -5000)]
    assert balance(db_settings, card_id) == 0  # nobody else can use it meanwhile

    assert pay(sam, order["id"]).json()["status"] == "paid"

    assert sql("SELECT amount_cents FROM payments WHERE order_id = :id", {"id": order["id"]}) == [
        (800,)
    ]
    assert entries(sql) == [("reserve", -5000), ("release", 5000), ("spend", -5000)]
    assert balance(db_settings, card_id) == 0
    detail = sam.get(f"/api/orders/{order['id']}").json()
    assert (detail["gift_card_cents"], detail["card_amount_cents"]) == (5000, 800)

    mailer = FakeMailer()
    send_emails(db_settings, mailer, Clock(FRIDAY))
    [confirmation] = mailer.sent
    assert "Total $58.00 Paid by gift card $50.00 Paid by card $8.00" in " ".join(
        body(confirmation, "plain").split()
    )
    assert "Paid by gift card" in body(confirmation, "html")


def test_an_order_covered_completely_needs_no_payment_card(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    sql("UPDATE products SET price_cents = 1000 WHERE id = :id", {"id": LAMP})
    order = checkout(sam, address, code).json()
    assert (order["gift_card_cents"], order["card_amount_cents"]) == (2800, 0)
    provider(sam).down = True  # nothing to charge, so the payment provider isn't needed

    paid = pay_without_card(sam, order["id"], key="once")
    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "paid"
    assert pay_without_card(sam, order["id"], key="once").json() == paid.json()  # a resend

    assert balance(db_settings, card_id) == 2200
    assert sql("SELECT count(*) FROM payments WHERE order_id = :id", {"id": order["id"]}) == [(0,)]
    assert sam.get("/api/cart").json()["item_count"] == 0
    mailer = FakeMailer()
    send_emails(db_settings, mailer, Clock(FRIDAY))
    text = body(mailer.sent[0], "plain")
    assert "Paid by gift card" in text
    assert "Paid by card" not in text


@pytest.mark.parametrize(
    ("lamp_cents", "by_gift_card", "by_card"),
    [
        (3200, 5000, 0),  # $50.00: covered to the cent
        (3201, 4951, 50),  # $50.01: a cent can't be charged, so the gift card pays 49 less
        (3249, 4999, 50),
        (3250, 5000, 50),  # $50.50: exactly the smallest charge
    ],
)
def test_the_payment_card_never_gets_less_than_can_be_charged(
    sam: TestClient,
    address: str,
    code: str,
    card_id: uuid.UUID,
    sql: Sql,
    db_settings: Settings,
    lamp_cents: int,
    by_gift_card: int,
    by_card: int,
) -> None:
    sql(
        "UPDATE products SET price_cents = :cents WHERE id = :id", {"cents": lamp_cents, "id": LAMP}
    )

    order = checkout(sam, address, code).json()

    assert pay(sam, order["id"]).json()["status"] == "paid"
    assert (order["gift_card_cents"], order["card_amount_cents"]) == (by_gift_card, by_card)
    assert balance(db_settings, card_id) == 5000 - by_gift_card


def test_what_is_left_pays_for_a_later_order(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    sql("UPDATE products SET price_cents = 1000 WHERE id = :id", {"id": LAMP})
    pay_without_card(sam, checkout(sam, address, code).json()["id"])
    put_in_cart(sam, LAMP)

    order = checkout(sam, address, code).json()

    assert (order["gift_card_cents"], order["card_amount_cents"]) == (2200, 600)
    assert pay(sam, order["id"]).json()["status"] == "paid"
    assert balance(db_settings, card_id) == 0


def test_an_order_with_money_left_to_pay_needs_a_card(
    sam: TestClient, address: str, code: str, sql: Sql
) -> None:
    order_id = checkout(sam, address, code).json()["id"]
    refused = pay_without_card(sam, order_id)
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "payment_card_required"
    assert entries(sql) == [("reserve", -5000)]  # still waiting to be paid


def test_a_declined_card_gives_the_money_back_and_a_retry_takes_it_again(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    first = checkout(sam, address, code).json()["id"]
    assert pay(sam, first, "fake_declined").json()["status"] == "declined"
    assert entries(sql) == [("reserve", -5000), ("release", 5000)]
    assert balance(db_settings, card_id) == 5000

    second = checkout(sam, address, code).json()["id"]
    assert pay(sam, second).json()["status"] == "paid"
    assert balance(db_settings, card_id) == 0


@pytest.mark.parametrize("card", ["fake_unavailable", "fake_3ds"])
def test_an_unfinished_order_doesnt_hide_its_money_from_its_own_customer(
    sam: TestClient,
    address: str,
    code: str,
    card_id: uuid.UUID,
    db_settings: Settings,
    card: str,
) -> None:
    """The payment got no answer, or 3D Secure was abandoned: the order still holds all $50.
    Trying again replaces it, so the page must not say the card is empty."""
    pay(sam, checkout(sam, address, code).json()["id"], card)
    assert balance(db_settings, card_id) == 0

    assert quote(sam, address, code).json()["gift_card"]["amount_cents"] == 5000
    retry = checkout(sam, address, code)
    assert retry.status_code == 201, retry.text
    assert pay(sam, retry.json()["id"]).json()["status"] == "paid"
    assert balance(db_settings, card_id) == 0


def test_changing_the_cart_gives_the_money_back(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, db_settings: Settings
) -> None:
    checkout(sam, address, code)
    put_in_cart(sam, LAMP)  # cancels the unpaid order (ADR-0018)
    assert balance(db_settings, card_id) == 5000


@pytest.mark.parametrize(
    ("event", "left", "last"),
    [
        ("succeeded", 0, "spend"),
        ("payment_failed", 5000, "release"),
    ],
)
def test_after_3d_secure_the_webhook_spends_the_money_or_gives_it_back(
    sam: TestClient,
    address: str,
    code: str,
    card_id: uuid.UUID,
    sql: Sql,
    db_settings: Settings,
    event: str,
    left: int,
    last: str,
) -> None:
    order_id = checkout(sam, address, code).json()["id"]
    assert pay(sam, order_id, "fake_3ds").json()["status"] == "requires_action"
    assert entries(sql) == [("reserve", -5000)]  # held while the bank decides

    [(intent,)] = sql(
        "SELECT provider_payment_id FROM payments WHERE order_id = :id", {"id": order_id}
    )
    sql("UPDATE payments SET provider = 'stripe'")  # as if Stripe had made it
    for event_id in ("evt_1", "evt_2"):  # the same news twice changes nothing
        send(sam, intent_event(event_id, event, intent))
    assert work(db_settings, Clock(FRIDAY)) == 2

    assert balance(db_settings, card_id) == left
    assert entries(sql)[-1][0] == last
    assert len(entries(sql)) == (3 if last == "spend" else 2)


def test_checkout_refuses_when_the_card_covers_less_than_shown(
    sam: TestClient, shop: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql
) -> None:
    [(order_id,)] = sql("SELECT id FROM orders")
    shown = quote(sam, address, code).json()["gift_card"]["amount_cents"]
    sql(
        "INSERT INTO gift_card_ledger (gift_card_id, order_id, kind, amount_cents, at)"
        " VALUES (:card, :order, 'spend', -3000, now())",
        {"card": card_id, "order": order_id},
    )

    refused = checkout(sam, address, code, expected=shown)

    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "total_changed"
    assert sql("SELECT count(*) FROM orders") == [(1,)]  # only the one that bought the card
    assert checkout(sam, address, code).json()["card_amount_cents"] == LAMP_TO_GERMANY - 2000


def test_checkout_loses_the_race_for_the_last_money(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    """Another order takes the money after checkout read the balance and before it could reserve:
    checkout waits for the card's lock, reads again, and refuses instead of overdrawing it."""
    [(other_order,)] = sql("SELECT id FROM orders")
    request = {
        "address_id": address,
        "expected_total_cents": LAMP_TO_GERMANY,
        "pay_with_gift_card": {"code": code, "expected_cents": 5000},
    }
    headers = csrf_headers(sam)

    async def race() -> Any:
        engine = create_engine(db_settings)
        try:
            async with (
                create_sessionmaker(engine, db_settings)() as db,
                engine.connect() as watcher,
            ):
                await reserve(db, card_id, other_order, 3000, FRIDAY)
                await db.flush()  # not committed: checkout still reads $50
                posted = asyncio.create_task(
                    asyncio.to_thread(sam.post, "/api/cart/checkout", json=request, headers=headers)
                )
                waiting = text("SELECT count(*) FROM pg_locks WHERE NOT granted")
                async with asyncio.timeout(20):
                    while not await watcher.scalar(waiting):
                        assert not posted.done(), "checkout didn't wait for the card's lock"
                        await asyncio.sleep(0.02)
                await db.commit()
                return await posted
        finally:
            await engine.dispose()

    refused = asyncio.run(race())
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "total_changed"
    assert balance(db_settings, card_id) == 2000
    assert sql("SELECT count(*) FROM orders") == [(1,)]


def test_an_empty_card_says_so(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql
) -> None:
    sql(
        "INSERT INTO gift_card_ledger (gift_card_id, kind, amount_cents, at)"
        " VALUES (:card, 'void', -5000, now())",
        {"card": card_id},
    )
    refused = quote(sam, address, code)
    assert refused.status_code == 400
    assert refused.json()["error"] == {
        "code": "gift_card_empty",
        "message": "There's no money left on this gift card.",
    }


def test_a_gift_card_cant_buy_a_gift_card(
    sam: TestClient, shop: TestClient, address: str, code: str
) -> None:
    put_in_cart(shop, CARD_50)
    refused = quote(shop, None, code)
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "gift_card_not_usable"

    # In a mixed cart it pays for the rest only.
    put_in_cart(sam, CARD_50)
    sam_quote = quote(sam, address, code).json()
    assert sam_quote["total_cents"] == LAMP_TO_GERMANY + 5000
    assert sam_quote["gift_card"]["amount_cents"] == 5000
    lamp = next(x for x in sam_quote["cart"]["lines"] if x["product"]["id"] == str(LAMP))
    sam.delete(f"/api/cart/items/{lamp['id']}", headers=csrf_headers(sam))
    assert quote(sam, None, code).json()["error"]["code"] == "gift_card_not_usable"


def test_wrong_codes_get_one_answer_and_run_out(
    sam: TestClient, address: str, code: str, db_settings: Settings
) -> None:
    for _ in range(db_settings.gift_card_failures_per_user):
        wrong = quote(sam, address, "SPOOL-2222-2222-2222-2222")
        assert wrong.status_code == 400
        assert wrong.json()["error"] == {
            "code": "gift_card_invalid",
            "message": "That gift card code isn't valid.",
        }
    # From here on even a right code gets no answer: a guesser can't tell when they hit one.
    assert quote(sam, address, code).status_code == 429
    refused = sam.post(
        "/api/cart/checkout",
        json={
            "address_id": address,
            "expected_total_cents": LAMP_TO_GERMANY,
            "pay_with_gift_card": {"code": code, "expected_cents": 5000},
        },
        headers=csrf_headers(sam),
    )
    assert refused.status_code == 429  # checkout is no way around the limit
    assert quote(sam, address, None).status_code == 200  # the shop itself keeps working


def test_a_card_not_sent_yet_has_no_code_to_use(shop: TestClient, sql: Sql) -> None:
    put_in_cart(shop, CARD_50)
    buy(shop, **{**SAM, "send_on": "2027-02-14"})
    assert sql("SELECT status, code_hash FROM gift_cards") == [("scheduled", None)]


def test_an_abandoned_order_gives_the_money_back_once(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, db_settings: Settings
) -> None:
    # The $50 card leaves $8 of the order for a payment card, whose bank asks for 3D Secure.
    order = checkout(sam, address, code).json()
    assert pay(sam, order["id"], "fake_3ds").json()["status"] == "requires_action"
    assert balance(db_settings, card_id) == 5000 - order["gift_card_cents"]

    assert outcomes(sweep(db_settings, provider(sam), FRIDAY + HOUR)) == ["canceled"]
    assert balance(db_settings, card_id) == 5000

    assert sweep(db_settings, provider(sam), FRIDAY + 2 * HOUR) == []
    assert balance(db_settings, card_id) == 5000


def test_two_replaced_orders_sharing_a_card_dont_deadlock(
    sam: TestClient, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    """Two carts whose unpaid orders hold the same card check out again at the same moment. Each
    transaction releases its old hold, then reserves. The release's foreign key check shares the
    card's row, so a `reserve` lock that conflicts with sharing would have each wait for the
    other, forever."""
    [(order_id,)] = sql("SELECT id FROM orders")
    old, new = uuid.uuid4(), uuid.uuid4()
    columns = (
        "user_id, cart_id, subtotal_cents, shipping_cents, discount_cents, gift_card_cents,"
        " total_cents, card_amount_cents, currency, promo_code, device_id, created_at, pay_by"
    )
    for copy in (old, new):
        sql(
            f"INSERT INTO orders (id, status, {columns})"  # noqa: S608
            f" SELECT :copy, 'declined', {columns} FROM orders WHERE id = :id",
            {"copy": copy, "id": order_id},
        )

    async def race() -> None:
        engine = create_engine(db_settings)
        sessions = create_sessionmaker(engine, db_settings)
        both_released = asyncio.Barrier(2)

        async def hold(db: AsyncSession, order: uuid.UUID) -> None:
            await reserve(db, card_id, order, 2000, FRIDAY)
            await db.commit()

        async def replace(order: uuid.UUID) -> None:
            async with sessions() as db:
                await release(db, order, FRIDAY)
                await db.flush()
                await both_released.wait()
                await hold(db, order)

        try:
            for order in (old, new):
                async with sessions() as db:
                    await hold(db, order)
            await asyncio.wait_for(asyncio.gather(replace(old), replace(new)), timeout=20)
        finally:
            await engine.dispose()

    asyncio.run(race())
    assert balance(db_settings, card_id) == 1000


def test_an_order_gift_cards_pay_for_is_decided_by_payguard_too(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    sql("UPDATE products SET price_cents = 1000 WHERE id = :id", {"id": LAMP})
    order = checkout(sam, address, code).json()
    assert order["card_amount_cents"] == 0
    risk = FakeRisk("block")
    sam.app.state.risk_service = risk  # type: ignore[attr-defined]
    assert pay_without_card(sam, order["id"]).json()["status"] == "declined"
    assert risk.requests[0].card is None
    assert risk.requests[0].order.gift_card_cents_redeemed == order["gift_card_cents"]
    assert balance(db_settings, card_id) == 5000  # blocked: the held money goes back


def test_an_order_gift_cards_pay_for_can_be_held_for_review(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    sql("UPDATE products SET price_cents = 1000 WHERE id = :id", {"id": LAMP})
    order = checkout(sam, address, code).json()
    sam.app.state.risk_service = FakeRisk("review")  # type: ignore[attr-defined]
    assert pay_without_card(sam, order["id"]).json()["status"] == "in_review"
    # No card to hold: the gift card money stays reserved, not spent, until the review.
    assert balance(db_settings, card_id) == 5000 - order["gift_card_cents"]
    assert sql(
        "SELECT kind FROM gift_card_ledger WHERE order_id = :id ORDER BY at", {"id": order["id"]}
    ) == [("reserve",)]
    assert sql("SELECT status FROM shipments WHERE order_id = :id", {"id": order["id"]}) == [
        ("on_hold",)
    ]
