"""Deciding an order held for review (S6, reviews.py): an admin approves or rejects it, or the
store rejects it at the deadline, a day before the card hold would run out (ADR-0029). Real
Postgres, on the flower tests' fixed clock, with the FakeProvider the order was paid with.
"""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from conftest import LAMP, FakeRisk, Sql
from fastapi.testclient import TestClient
from test_store_api_admin import ADMIN, audit, promote
from test_store_api_auth import csrf_headers, signup
from test_store_api_emails import FakeMailer, body, send_emails
from test_store_api_flowers import FRIDAY, FixedClock, florist
from test_store_api_gift_card_ledger import balance
from test_store_api_gift_cards import shop
from test_store_api_pay import pay, provider
from test_store_api_redemption import address, card_id, checkout, code, pay_without_card, sam
from test_store_api_review_hold import assert_held, mixed_order, payment_events
from test_store_api_webhooks import Clock, intent_event, send, work

from store_api.app import create_app
from store_api.db import create_engine, create_sessionmaker
from store_api.orders import REVIEW_FOR
from store_api.payments import PaymentProvider
from store_api.reviews import Overdue, count_due_soon, reject_next_overdue
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = ["address", "card_id", "code", "florist", "mixed_order", "sam", "shop"]
pytestmark = pytest.mark.integration

DEADLINE = FRIDAY + REVIEW_FOR


@pytest.fixture
def reviewer(shop: TestClient, clean_state: Settings) -> Iterator[TestClient]:
    """An admin, on the same FakeProvider as the shop: it holds the money to take or release."""
    app = create_app(clean_state, clock=FixedClock(), payment_provider=provider(shop))
    with TestClient(app) as client:
        signup(client, email=ADMIN)
        assert promote(clean_state, ADMIN)
        yield client


@pytest.fixture
def held(shop: TestClient, mixed_order: str, sql: Sql) -> str:
    """The lamp and a $50 e-gift card, in review with the card's money held."""
    assert pay(shop, mixed_order).json()["status"] == "in_review"
    return mixed_order


def decide(client: TestClient, order_id: str, decision: str, note: str = "Called them") -> Any:
    return client.post(
        f"/api/admin/reviews/{order_id}/decision",
        json={"decision": decision, "note": note},
        headers=csrf_headers(client),
    )


def review(sql: Sql) -> list[tuple[Any, ...]]:
    return sql(
        "SELECT r.decision, u.email, r.decided_at FROM reviews r"
        " LEFT JOIN users u ON u.id = r.decided_by"
    )


def decided_events(sql: Sql) -> list[tuple[Any, ...]]:
    return sql(
        "SELECT value->'payload'->>'decision', value->'payload'->>'reviewer_id_hash' IS NOT NULL"
        " FROM outbox_events WHERE value->>'event_type' = 'review.decided'"
    )


def shipment_events(sql: Sql) -> list[tuple[Any, ...]]:
    return sql(
        "SELECT value->>'event_type' FROM outbox_events"
        " WHERE value->>'event_type' LIKE 'shipment.%' ORDER BY id"
    )


def at_deadline(
    settings: Settings, provider: PaymentProvider, now: Any, *, limit: int = 10
) -> list[Overdue]:
    """Run the worker's deadline job until nothing is overdue. Fails instead of looping."""

    async def drain() -> list[Overdue]:
        engine = create_engine(settings)
        done: list[Overdue] = []
        try:
            while rejected := await reject_next_overdue(
                create_sessionmaker(engine, settings), Clock(now), provider
            ):
                done.append(rejected)
                assert len(done) <= limit, "the same review keeps coming back"
        finally:
            await engine.dispose()
        return done

    return asyncio.run(drain())


def due_soon(settings: Settings, now: Any) -> int:
    async def count() -> int:
        engine = create_engine(settings)
        try:
            return await count_due_soon(create_sessionmaker(engine, settings), Clock(now))
        finally:
            await engine.dispose()

    return asyncio.run(count())


def assert_given_back(sql: Sql) -> None:
    """Canceled: the hold released, nothing ships, no card is sent, and the customer is told."""
    assert sql("SELECT status FROM orders") == [("canceled",)]
    assert sql("SELECT status, captured_at FROM payments") == [("canceled", None)]
    assert sql("SELECT status FROM carts") == [("checked_out",)]  # a new visit, a new cart
    assert sql("SELECT status, next_move_at FROM shipments") == [("canceled", None)]
    assert sql("SELECT status FROM gift_cards") == [("canceled",)]
    assert sql("SELECT kind FROM emails") == [("order_not_confirmed",)]
    assert payment_events(sql) == [("payment.authorized", "manual"), ("payment.canceled", None)]
    assert shipment_events(sql) == [("shipment.canceled",)]


def test_approving_takes_the_held_money_and_the_order_goes_ahead(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql, db_settings: Settings
) -> None:
    decided = decide(reviewer, held, "approve", "  Regular customer, new address ")

    assert decided.status_code == 200, decided.text
    assert decided.json() == {
        "order_id": held,
        "decision": "approve",
        "order_status": "paid",
        "blocked": [],
    }
    assert provider(shop).capture_calls == 1
    assert sql("SELECT status FROM orders") == [("paid",)]
    assert sql("SELECT status, captured_at FROM payments") == [("succeeded", FRIDAY)]
    # Shipped from now on, the e-gift card on its way, the customer told.
    assert sql("SELECT status, next_move_at FROM shipments") == [("pending", FRIDAY)]
    assert sql("SELECT status FROM gift_cards") == [("scheduled",)]
    assert sql("SELECT kind FROM emails ORDER BY kind") == [
        ("gift_card",),
        ("order_confirmation",),
    ]
    # The hold was news when it happened: only the capture is new.
    assert payment_events(sql) == [("payment.authorized", "manual"), ("payment.captured", None)]
    assert shipment_events(sql) == [("shipment.released",)]
    assert review(sql) == [("approve", ADMIN, FRIDAY)]
    assert decided_events(sql) == [("approve", True)]
    [(order_id,)] = sql("SELECT id FROM orders")
    assert audit(sql) == [
        (ADMIN, "review.approve", order_id, "Regular customer, new address", FRIDAY)
    ]

    # Stripe's news of the capture comes after: nothing left to do.
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
    sql("UPDATE payments SET provider = 'stripe'")
    send(shop, intent_event("evt_taken", "succeeded", payment_id))
    assert work(db_settings, Clock(FRIDAY)) == 1
    assert sql("SELECT status FROM webhook_events") == [("processed",)]


def test_rejecting_releases_the_hold_and_gives_everything_back(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql
) -> None:
    decided = decide(reviewer, held, "reject", "Card reported stolen")

    assert decided.json() == {
        "order_id": held,
        "decision": "reject",
        "order_status": "canceled",
        "blocked": [],
    }
    assert provider(shop).capture_calls == 0
    assert_given_back(sql)
    assert review(sql) == [("reject", ADMIN, FRIDAY)]
    assert decided_events(sql) == [("reject", True)]
    assert [action for _, action, *_ in audit(sql)] == ["review.reject"]


# What the customer must never read in it: why, or that anyone looked.
UNSAID = ("review", "fraud", "stolen", "risk", "reject", "suspicious")


def sent_to_customer(settings: Settings) -> Any:
    mailer = FakeMailer()
    send_emails(settings, mailer, Clock(FRIDAY))
    [message] = mailer.sent
    return message


def test_the_customer_hears_the_order_wont_happen_and_nothing_was_charged_but_not_why(
    reviewer: TestClient, held: str, db_settings: Settings
) -> None:
    decide(reviewer, held, "reject", "Card reported stolen")

    message = sent_to_customer(db_settings)
    assert message["To"] == "alex@example.com"
    assert message["Subject"] == f"We couldn't confirm your Spool order {held[:8]}"
    text = body(message, "plain")
    assert text.startswith("We couldn't confirm your order.\n\nOrder ")
    assert "Nothing was charged. We've released the hold of $108.00 on your card." in text
    assert "gift card" not in text  # it bought one, but paid with none
    for part in (text, body(message, "html")):
        assert not [word for word in UNSAID if word in part.lower()]


def test_an_approve_that_finds_the_hold_gone_tells_the_customer_too(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql, db_settings: Settings
) -> None:
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
    provider(shop).expire_hold(payment_id)
    decide(reviewer, held, "approve")
    assert "Nothing was charged." in body(sent_to_customer(db_settings), "plain")


@pytest.mark.parametrize("first", ["approve", "reject"])
def test_a_review_is_decided_once(reviewer: TestClient, held: str, sql: Sql, first: str) -> None:
    assert decide(reviewer, held, first).status_code == 200
    for second in ("approve", "reject"):
        again = decide(reviewer, held, second)
        assert (again.status_code, again.json()["error"]["code"]) == (409, "not_in_review")
    assert len(review(sql)) == len(decided_events(sql)) == len(audit(sql)) == 1


def test_only_orders_in_review_can_be_decided(
    shop: TestClient, reviewer: TestClient, mixed_order: str, sql: Sql
) -> None:
    unpaid = decide(reviewer, mixed_order, "approve")
    assert (unpaid.status_code, unpaid.json()["error"]["code"]) == (409, "not_in_review")
    missing = decide(reviewer, str(uuid.uuid4()), "approve")
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "order_not_found")
    assert sql("SELECT status FROM orders") == [("pending_payment",)]
    assert audit(sql) == []


def test_customers_cant_decide_and_a_reason_is_required(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql
) -> None:
    assert decide(shop, held, "approve").status_code == 403
    assert decide(reviewer, held, "approve", note="   ").status_code == 422
    assert_held(sql)


def test_approving_after_the_hold_ran_out_cancels_the_order(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql
) -> None:
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
    provider(shop).expire_hold(payment_id)  # say, the worker was down for the deadline

    decided = decide(reviewer, held, "approve")

    assert decided.json()["order_status"] == "canceled"  # nothing left to take
    assert_given_back(sql)
    assert review(sql) == [("approve", ADMIN, FRIDAY)]  # still what the person judged


def test_rejecting_money_already_taken_leaves_the_order_paid(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql
) -> None:
    """Taken outside a review (say, in Stripe's Dashboard): the provider decides (ADR-0017), and
    giving the money back is a refund."""
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
    asyncio.run(provider(shop).capture(provider_payment_id=payment_id))

    decided = decide(reviewer, held, "reject")

    assert decided.json()["order_status"] == "paid"
    assert sql("SELECT status FROM orders") == [("paid",)]
    assert sql("SELECT status FROM payments") == [("succeeded",)]
    assert review(sql) == [("reject", ADMIN, FRIDAY)]


def test_with_the_provider_down_nothing_is_decided(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql
) -> None:
    provider(shop).down = True
    for decision in ("approve", "reject"):
        answer = decide(reviewer, held, decision)
        assert (answer.status_code, answer.json()["error"]["code"]) == (503, "payment_unavailable")
    assert_held(sql)
    assert review(sql) == [(None, None, None)]
    assert audit(sql) == []


def test_nobody_deciding_in_time_rejects_the_order_a_day_before_the_hold_runs_out(
    shop: TestClient, held: str, sql: Sql, db_settings: Settings
) -> None:
    assert sql("SELECT opened_at, decide_by FROM reviews") == [(FRIDAY, DEADLINE)]
    assert timedelta(days=6) == DEADLINE - FRIDAY  # the hold lasts 7

    # A day before, the alert's count says so; before that, nothing.
    assert due_soon(db_settings, DEADLINE - timedelta(days=1, seconds=1)) == 0
    assert due_soon(db_settings, DEADLINE - timedelta(days=1)) == 1
    assert at_deadline(db_settings, provider(shop), DEADLINE - timedelta(seconds=1)) == []
    assert_held(sql)

    [(order_id,)] = sql("SELECT id FROM orders")
    assert at_deadline(db_settings, provider(shop), DEADLINE) == [Overdue(order_id, "canceled")]

    assert_given_back(sql)
    assert review(sql) == [("reject", None, DEADLINE)]  # nobody's judgment
    assert decided_events(sql) == [("reject", False)]
    assert audit(sql) == []  # no person did anything
    assert due_soon(db_settings, DEADLINE) == 0


def test_a_decided_review_has_no_deadline(
    reviewer: TestClient, shop: TestClient, held: str, sql: Sql, db_settings: Settings
) -> None:
    decide(reviewer, held, "approve")
    assert due_soon(db_settings, DEADLINE) == 0
    assert at_deadline(db_settings, provider(shop), DEADLINE) == []
    assert sql("SELECT status FROM orders") == [("paid",)]


def test_with_the_provider_down_at_the_deadline_the_store_tries_again(
    shop: TestClient, held: str, sql: Sql, db_settings: Settings
) -> None:
    provider(shop).down = True
    [(order_id,)] = sql("SELECT id FROM orders")
    assert at_deadline(db_settings, provider(shop), DEADLINE) == [Overdue(order_id, "retry")]
    assert_held(sql)
    assert sql("SELECT decision, decide_by FROM reviews") == [
        (None, DEADLINE + timedelta(minutes=5))
    ]

    provider(shop).down = False
    later = DEADLINE + timedelta(minutes=5)
    assert at_deadline(db_settings, provider(shop), later) == [Overdue(order_id, "canceled")]
    assert_given_back(sql)


def test_a_rejected_order_gift_cards_paid_for_gives_their_money_back(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    sql("UPDATE products SET price_cents = 1000 WHERE id = :id", {"id": LAMP})
    order = checkout(sam, address, code).json()
    sam.app.state.risk_service = FakeRisk("review")  # type: ignore[attr-defined]
    assert pay_without_card(sam, order["id"]).json()["status"] == "in_review"
    with TestClient(create_app(db_settings, clock=FixedClock())) as admin:
        signup(admin, email=ADMIN)
        assert promote(db_settings, ADMIN)
        assert decide(admin, order["id"], "reject").json()["order_status"] == "canceled"

    assert balance(db_settings, card_id) == 5000
    mailer = FakeMailer()
    send_emails(db_settings, mailer, Clock(FRIDAY))
    [message] = [m for m in mailer.sent if m["To"] == "sam@example.com"]
    text = body(message, "plain")
    assert "Nothing was charged. The $28.00 from your gift card is back on it." in text
    assert "hold" not in text  # no card, nothing held on one


def test_an_order_gift_cards_pay_for_is_approved_without_a_card(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    sql("UPDATE products SET price_cents = 1000 WHERE id = :id", {"id": LAMP})
    order = checkout(sam, address, code).json()
    sam.app.state.risk_service = FakeRisk("review")  # type: ignore[attr-defined]
    assert pay_without_card(sam, order["id"]).json()["status"] == "in_review"
    with TestClient(create_app(db_settings, clock=FixedClock())) as admin:
        signup(admin, email=ADMIN)
        assert promote(db_settings, ADMIN)
        assert decide(admin, order["id"], "approve").json()["order_status"] == "paid"

    # The reserved money is spent: the card's balance stays down.
    assert balance(db_settings, card_id) == 5000 - order["gift_card_cents"]
    kinds = sql(
        "SELECT kind FROM gift_card_ledger WHERE order_id = :id ORDER BY id", {"id": order["id"]}
    )
    assert kinds == [("reserve",), ("release",), ("spend",)]
    assert sql("SELECT status FROM shipments WHERE order_id = :id", {"id": order["id"]}) == [
        ("pending",)
    ]
