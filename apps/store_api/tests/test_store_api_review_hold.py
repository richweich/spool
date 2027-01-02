"""PayGuard says `review` (S6): the card's money is held, not taken, and the order waits
`in_review` with its shipments on hold and its e-gift cards unissued. Real Postgres, on the
flower tests' fixed clock; PayGuard is a fake that answers `review`.
"""

from typing import Any

import pytest
from conftest import LAMP, FakeRisk, Sql
from fastapi.testclient import TestClient
from test_store_api_checkout import save_address
from test_store_api_flowers import FRIDAY, GERMANY, florist
from test_store_api_gift_cards import CARD_50, SAM, checkout, put_in_cart, shop
from test_store_api_pay import pay, provider
from test_store_api_risk import use
from test_store_api_webhooks import Clock, intent_event, send, work

from store_api.settings import Settings

__all__ = ["florist", "shop"]  # fixtures, imported so pytest finds them here too
pytestmark = pytest.mark.integration


@pytest.fixture
def mixed_order(shop: TestClient) -> str:
    """The $40 lamp (shipped to Germany) and a $50 e-gift card for Sam, PayGuard reviewing."""
    put_in_cart(shop, CARD_50, LAMP)
    order = checkout(shop, save_address(shop, GERMANY), gift_cards=SAM).json()
    use(shop, FakeRisk("review"))
    return str(order["id"])


def payment_events(sql: Sql) -> list[tuple[Any, ...]]:
    return sql(
        "SELECT value->>'event_type', value->'payload'->>'capture' FROM outbox_events"
        " WHERE value->>'event_type' LIKE 'payment.%' ORDER BY id"
    )


def assert_held(sql: Sql) -> None:
    """In review: held, not taken, and nothing of the order has started."""
    assert sql("SELECT status FROM orders") == [("in_review",)]
    assert sql("SELECT status, authorized_at IS NOT NULL, captured_at FROM payments") == [
        ("authorized", True, None)
    ]
    assert sql("SELECT status FROM carts") == [("checked_out",)]  # the basket is bought
    assert sql("SELECT status, next_move_at FROM shipments") == [("on_hold", None)]
    assert sql("SELECT status FROM gift_cards") == [("pending",)]  # no code, no email
    assert sql("SELECT kind FROM emails") == []  # the review decides what the customer hears
    assert payment_events(sql) == [("payment.authorized", "manual")]  # nothing captured


def test_review_holds_the_money_and_the_order_waits(
    shop: TestClient, mixed_order: str, sql: Sql
) -> None:
    response = pay(shop, mixed_order)

    assert response.json() == {
        "order_id": mixed_order,
        "status": "in_review",
        "client_secret": None,
        "message": "We're confirming your order.",
    }
    assert_held(sql)
    assert provider(shop).capture_calls == 0
    # Not payable again: the review decides.
    again = pay(shop, mixed_order, "fake_visa.other")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "order_not_payable")


def test_after_3d_secure_the_webhook_puts_the_order_in_review(
    shop: TestClient, mixed_order: str, sql: Sql, db_settings: Settings
) -> None:
    assert pay(shop, mixed_order, "fake_3ds").json()["status"] == "requires_action"
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
    provider(shop).finish_3d_secure(payment_id)  # held at the provider, not charged
    sql("UPDATE payments SET provider = 'stripe'")  # so Stripe's events find it

    send(shop, intent_event("evt_held", "amount_capturable_updated", payment_id))
    assert work(db_settings, Clock(FRIDAY)) == 1
    assert_held(sql)

    # The same news again changes nothing. Money taken while in review, outside a review (say,
    # in Stripe's Dashboard), is a contradiction for a person to look at.
    send(shop, intent_event("evt_held_again", "amount_capturable_updated", payment_id))
    send(shop, intent_event("evt_taken", "succeeded", payment_id))
    assert work(db_settings, Clock(FRIDAY)) == 2
    assert sql("SELECT provider_event_id, status FROM webhook_events ORDER BY received_at") == [
        ("evt_held", "processed"),
        ("evt_held_again", "processed"),
        ("evt_taken", "failed"),
    ]
    assert_held(sql)


def test_a_hold_reported_for_a_declined_order_is_a_contradiction(
    shop: TestClient, mixed_order: str, sql: Sql, db_settings: Settings
) -> None:
    assert pay(shop, mixed_order, "fake_3ds").json()["status"] == "requires_action"
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
    sql("UPDATE payments SET provider = 'stripe'")
    send(shop, intent_event("evt_no", "payment_failed", payment_id, last_payment_error={}))
    send(shop, intent_event("evt_held", "amount_capturable_updated", payment_id))
    assert work(db_settings, Clock(FRIDAY)) == 2

    assert sql("SELECT status FROM orders") == [("declined",)]
    assert sql("SELECT provider_event_id, status FROM webhook_events ORDER BY received_at") == [
        ("evt_no", "processed"),
        ("evt_held", "failed"),
    ]
