"""Stripe webhooks: `POST /webhooks/stripe` stores signed events once; the worker applies them.

Orders are paid through the fake provider, then their payment is relabelled as Stripe's, so the
events below can refer to it: the webhook path is the same whichever provider made the payment.
"""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import stripe
from conftest import Sql
from fastapi.testclient import TestClient
from pydantic import SecretStr
from test_store_api_checkout import apply_promo, checkout, customer, save_address
from test_store_api_pay import pay

from store_api.app import create_app
from store_api.db import create_engine, create_sessionmaker
from store_api.settings import Settings
from store_api.worker import MAX_ATTEMPTS, process_next

__all__ = ["customer"]  # a fixture, imported so pytest finds it here too
pytestmark = pytest.mark.integration

SECRET = "whsec_test"  # conftest's settings
signing: Any = stripe.WebhookSignature  # its helpers are untyped


def send(
    client: TestClient, event: dict[str, Any], *, secret: str = SECRET, at: int | None = None
) -> Any:
    body = json.dumps(event)
    header = signing.generate_signature_header(body, secret, timestamp=at)
    # Stripe is a server: it never holds our session cookie. Send without the customer's
    # cookies (set aside, then restored), or the CSRF check rightly refuses the request.
    saved = list(client.cookies.jar)
    client.cookies.clear()
    try:
        return client.post(
            "/webhooks/stripe",
            content=body,
            headers={"Stripe-Signature": header, "Content-Type": "application/json"},
        )
    finally:
        for cookie in saved:
            client.cookies.jar.set_cookie(cookie)


def intent_event(event_id: str, kind: str, intent_id: str, **intent: Any) -> dict[str, Any]:
    return {
        "id": event_id,
        "object": "event",
        "type": f"payment_intent.{kind}",
        "data": {"object": {"id": intent_id, "object": "payment_intent", **intent}},
    }


class Clock:
    def __init__(self, now: datetime) -> None:
        self.moment = now

    def now(self) -> datetime:
        return self.moment


def work(settings: Settings, clock: Clock | None = None) -> int:
    """Run the worker until nothing is due; how many events it handled."""

    async def drain() -> int:
        engine = create_engine(settings)
        handled = 0
        try:
            while await process_next(
                create_sessionmaker(engine, settings), clock or Clock(datetime.now(UTC))
            ):
                handled += 1
        finally:
            await engine.dispose()
        return handled

    return asyncio.run(drain())


@pytest.fixture
def waiting_for_bank(customer: TestClient, sql: Sql) -> str:
    """An order in requires_action after 3D Secure, with a promo use reserved; its Stripe ID."""
    apply_promo(customer)
    order_id = checkout(customer, save_address(customer)).json()["id"]
    assert pay(customer, order_id, "fake_3ds").json()["status"] == "requires_action"
    sql("UPDATE payments SET provider = 'stripe'")
    [(intent_id,)] = sql("SELECT provider_payment_id FROM payments")
    return str(intent_id)


def test_a_signed_event_is_stored_once(client: TestClient, sql: Sql) -> None:
    event = intent_event("evt_1", "succeeded", "pi_1")
    assert send(client, event).json() == {"received": True}
    assert send(client, event).status_code == 200  # Stripe's retry: acknowledged, not stored again
    assert sql("SELECT provider_event_id, type, status, attempts FROM webhook_events") == [
        ("evt_1", "payment_intent.succeeded", "pending", 0)
    ]


def test_unsigned_forged_or_replayed_events_are_refused(client: TestClient, sql: Sql) -> None:
    event = intent_event("evt_1", "succeeded", "pi_1")
    assert client.post("/webhooks/stripe", json=event).status_code == 400  # no signature
    assert send(client, event, secret="whsec_someone_else").status_code == 400
    # A captured request replayed later: its signed timestamp is too old (5 minutes allowed).
    assert send(client, event, at=int(time.time()) - 600).status_code == 400
    body = json.dumps(event)
    header = signing.generate_signature_header(body, SECRET)
    tampered = body.replace("pi_1", "pi_2")
    response = client.post(
        "/webhooks/stripe", content=tampered, headers={"Stripe-Signature": header}
    )
    assert response.status_code == 400
    assert sql("SELECT count(*) FROM webhook_events") == [(0,)]


def test_without_a_secret_the_endpoint_is_off(db_settings: Settings, clean_state: Settings) -> None:
    settings = clean_state.model_copy(update={"stripe_webhook_secret": None})
    with TestClient(create_app(settings)) as client:
        assert send(client, intent_event("evt_1", "succeeded", "pi_1")).status_code == 404


def test_3d_secure_success_pays_the_order(
    customer: TestClient, waiting_for_bank: str, sql: Sql, db_settings: Settings
) -> None:
    send(customer, intent_event("evt_ok", "succeeded", waiting_for_bank))
    assert work(db_settings) == 1

    assert sql("SELECT status FROM orders") == [("paid",)]
    assert sql("SELECT status, captured_at IS NOT NULL FROM payments") == [("succeeded", True)]
    assert sql("SELECT status FROM carts") == [("checked_out",)]
    assert sql("SELECT used FROM promo_codes") == [(1,)]  # the reserved use is now spent
    assert sql("SELECT status, attempts, last_error FROM webhook_events") == [
        ("processed", 1, None)
    ]

    # The same news again under another event ID changes nothing.
    send(customer, intent_event("evt_ok_again", "succeeded", waiting_for_bank))
    assert work(db_settings) == 1
    assert sql("SELECT status FROM orders") == [("paid",)]


def test_3d_secure_failure_declines_and_gives_back_the_promo(
    customer: TestClient, waiting_for_bank: str, sql: Sql, db_settings: Settings
) -> None:
    error = {"code": "payment_intent_authentication_failure", "decline_code": None}
    send(
        customer,
        intent_event("evt_no", "payment_failed", waiting_for_bank, last_payment_error=error),
    )
    work(db_settings)

    assert sql("SELECT status FROM orders") == [("declined",)]
    assert sql("SELECT status, decline_code FROM payments") == [
        ("declined", "payment_intent_authentication_failure")
    ]
    assert sql("SELECT used FROM promo_codes") == [(0,)]
    assert sql("SELECT status FROM carts") == [("open",)]  # the customer can try another card


def test_a_late_failure_does_not_undo_a_payment(
    customer: TestClient, waiting_for_bank: str, sql: Sql, db_settings: Settings
) -> None:
    send(customer, intent_event("evt_ok", "succeeded", waiting_for_bank))
    send(customer, intent_event("evt_no", "payment_failed", waiting_for_bank))
    work(db_settings)
    assert sql("SELECT status FROM orders") == [("paid",)]
    # Contradicts what we know: kept for a person, not applied and not dropped.
    assert sql("SELECT provider_event_id, status FROM webhook_events ORDER BY received_at") == [
        ("evt_ok", "processed"),
        ("evt_no", "failed"),
    ]


def test_a_lost_answer_is_settled_by_the_webhook(
    customer: TestClient, sql: Sql, db_settings: Settings
) -> None:
    # The card was charged but /pay never heard back, and the customer doesn't retry. The
    # payment was saved before the charge (ADR-0015), so Stripe's event finds it.
    order_id = checkout(customer, save_address(customer)).json()["id"]
    assert pay(customer, order_id, "fake_lost_answer").status_code == 503
    sql("UPDATE payments SET provider = 'stripe'")
    [(intent_id, status)] = sql("SELECT provider_payment_id, status FROM payments")
    assert status == "pending"

    send(customer, intent_event("evt_late", "succeeded", intent_id))
    assert work(db_settings) == 1

    assert sql("SELECT status FROM orders") == [("paid",)]
    assert sql("SELECT status, captured_at IS NOT NULL FROM payments") == [("succeeded", True)]
    assert sql("SELECT count(*) FROM emails") == [(1,)]


def test_an_event_ahead_of_its_payment_waits_and_retries(
    client: TestClient, sql: Sql, db_settings: Settings
) -> None:
    send(client, intent_event("evt_early", "succeeded", "pi_not_yet"))
    now = datetime.now(UTC)
    assert work(db_settings, Clock(now)) == 1

    [(status, attempts, error, wait)] = sql(
        "SELECT status, attempts, last_error, process_after - :now FROM webhook_events",
        {"now": now},
    )
    assert (status, attempts) == ("pending", 1)
    assert "not found yet" in error
    assert wait == timedelta(seconds=2)  # backoff: 2 s, then 4, 8...
    assert work(db_settings, Clock(now)) == 0  # not due yet


def test_the_worker_gives_up_after_max_attempts(
    client: TestClient, sql: Sql, db_settings: Settings
) -> None:
    send(client, intent_event("evt_lost", "succeeded", "pi_never"))
    later = Clock(datetime.now(UTC))
    for _ in range(MAX_ATTEMPTS):
        assert work(db_settings, later) == 1
        later.moment += timedelta(hours=1)
    assert sql("SELECT status, attempts FROM webhook_events") == [("failed", MAX_ATTEMPTS)]


def test_other_event_types_are_ignored(client: TestClient, sql: Sql, db_settings: Settings) -> None:
    send(client, {"id": "evt_x", "type": "charge.updated", "data": {"object": {"id": "ch_1"}}})
    work(db_settings)
    assert sql("SELECT status FROM webhook_events") == [("processed",)]


@pytest.mark.parametrize("secret", ["sk_test_abc", "whatever"])
def test_only_a_webhook_signing_secret_is_accepted(secret: str) -> None:
    with pytest.raises(ValueError, match="whsec_"):
        Settings(
            db_host="db",
            db_password=SecretStr("pw"),
            identifier_hmac_key=SecretStr("k"),
            payment_provider="fake",
            stripe_webhook_secret=SecretStr(secret),
        )
