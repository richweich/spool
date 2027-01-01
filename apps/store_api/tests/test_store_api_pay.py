"""`POST /api/orders/{id}/pay` with the FakeProvider, against real Postgres.

The fake's tokens pick the outcome: fake_visa pays, fake_declined and fake_insufficient_funds
decline, fake_3ds asks for 3D Secure, fake_unavailable never answers, fake_lost_answer charges
the card but the answer never arrives (a timeout after the charge), fake_3ds_lost_answer the same
for a 3D Secure attempt.
"""

import asyncio
import uuid
from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers, signup
from test_store_api_checkout import apply_promo, checkout, customer, save_address

from store_api.payments import FakeProvider, InvalidPaymentToken

__all__ = ["customer"]  # a fixture, imported so pytest finds it here too
pytestmark = pytest.mark.integration


@pytest.fixture
def order_id(customer: TestClient) -> str:
    """An order waiting for payment: $70 of items, 25% off, shipped to the Philippines."""
    apply_promo(customer)
    response = checkout(customer, save_address(customer))
    assert response.status_code == 201, response.text
    order: str = response.json()["id"]
    return order


def pay(client: TestClient, order_id: str, card: str = "fake_visa", key: str | None = None) -> Any:
    headers = csrf_headers(client)
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(
        f"/api/orders/{order_id}/pay", json={"confirmation_token": card}, headers=headers
    )


def provider(client: TestClient) -> FakeProvider:
    fake: FakeProvider = client.app.state.payment_provider  # type: ignore[attr-defined]
    return fake


def test_a_good_card_pays_the_order_and_closes_the_cart(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    response = pay(customer, order_id)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "order_id": order_id,
        "status": "paid",
        "client_secret": None,
        "message": "Order placed.",
    }
    assert sql("SELECT status FROM orders") == [("paid",)]
    assert sql("SELECT status FROM carts") == [("checked_out",)]
    assert customer.get("/api/cart").json()["item_count"] == 0  # a fresh cart from here on
    assert sql("SELECT used FROM promo_codes") == [(1,)]  # the reserved use is now spent
    [payment] = sql(
        "SELECT provider, status, amount_cents, currency, card_brand, card_country,"
        " card_funding, decline_code, captured_at IS NOT NULL FROM payments"
    )
    assert payment == ("fake", "succeeded", 7450, "USD", "visa", "US", "credit", None, True)


def test_the_card_fingerprint_is_stored_only_as_a_keyed_hash(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    pay(customer, order_id)
    [(fingerprint_hash,)] = sql("SELECT card_fingerprint_hash FROM payments")
    assert len(fingerprint_hash) == 64
    assert "fp_visa" not in fingerprint_hash


@pytest.mark.parametrize(
    ("token", "reason"),
    [("fake_declined", "generic_decline"), ("fake_insufficient_funds", "insufficient_funds")],
)
def test_a_declined_card_ends_the_order_and_keeps_the_cart(
    customer: TestClient, order_id: str, sql: Sql, token: str, reason: str
) -> None:
    response = pay(customer, order_id, token)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "declined"
    # Same words for every reason: card testers learn nothing about which cards are real.
    assert body["message"] == "Your card was declined. Try another card."
    assert sql("SELECT status FROM orders") == [("declined",)]
    assert sql("SELECT status FROM carts") == [("open",)]
    assert customer.get("/api/cart").json()["item_count"] == 3
    assert sql("SELECT used FROM promo_codes") == [(0,)]  # the use is given back
    assert sql("SELECT decline_code FROM payments") == [(reason,)]  # kept for us, not shown


def test_after_a_decline_the_customer_checks_out_again(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    pay(customer, order_id, "fake_declined")
    [(address_id,)] = sql("SELECT id::text FROM addresses")

    retry = checkout(customer, address_id)
    assert retry.status_code == 201
    assert pay(customer, retry.json()["id"]).json()["status"] == "paid"
    assert sorted(sql("SELECT status FROM orders")) == [("declined",), ("paid",)]
    assert sql("SELECT used FROM promo_codes") == [(1,)]


def test_3d_secure_leaves_the_order_waiting_for_the_bank(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    response = pay(customer, order_id, "fake_3ds")

    body = response.json()
    assert (body["status"], body["message"]) == (
        "requires_action",
        "Your bank wants to confirm it's you.",
    )
    assert body["client_secret"].startswith("fake_pi_")
    assert sql("SELECT status FROM orders") == [("requires_action",)]
    assert sql("SELECT status, captured_at FROM payments") == [("requires_action", None)]
    assert sql("SELECT status FROM carts") == [("open",)]


def test_an_order_is_paid_only_once(customer: TestClient, order_id: str, sql: Sql) -> None:
    assert pay(customer, order_id).status_code == 200

    again = pay(customer, order_id)

    assert again.status_code == 409
    assert again.json()["error"]["code"] == "order_not_payable"
    assert provider(customer).confirm_calls == 1
    assert sql("SELECT count(*) FROM payments") == [(1,)]


def test_when_the_provider_is_down_the_order_waits_with_its_payment(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    response = pay(customer, order_id, "fake_unavailable")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "payment_unavailable"
    assert sql("SELECT status FROM orders") == [("pending_payment",)]
    # Saved before any card was charged (ADR-0015): a webhook could find it.
    [(payment_id, status)] = sql("SELECT provider_payment_id, status FROM payments")
    assert status == "pending"
    assert sql("SELECT used FROM promo_codes") == [(1,)]  # still reserved for the retry

    assert pay(customer, order_id).json()["status"] == "paid"
    assert sql("SELECT provider_payment_id, status FROM payments") == [(payment_id, "succeeded")]


def test_a_lost_answer_then_another_card_charges_once(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    # The first card is charged but the answer is lost; the customer tries another card.
    assert pay(customer, order_id, "fake_lost_answer").status_code == 503
    assert sql("SELECT status FROM orders") == [("pending_payment",)]

    retry = pay(customer, order_id, "fake_declined")

    assert retry.status_code == 200
    assert retry.json()["status"] == "paid"  # the first card's payment, not this card's decline
    assert provider(customer).confirm_calls == 1
    # The payment describes the card that was charged, not the one tried second.
    assert sql("SELECT status, card_brand, card_funding FROM payments") == [
        ("succeeded", "visa", "credit")
    ]
    assert sql("SELECT status FROM carts") == [("checked_out",)]
    assert sql("SELECT count(*) FROM emails") == [(1,)]


def test_a_lost_answer_then_the_same_card_charges_once(customer: TestClient, order_id: str) -> None:
    assert pay(customer, order_id, "fake_lost_answer").status_code == 503
    assert pay(customer, order_id, "fake_lost_answer").json()["status"] == "paid"
    assert provider(customer).confirm_calls == 1


def test_a_lost_answer_on_3d_secure_resumes_that_attempt(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    # Like Stripe when the confirm sets capture_method: the unfinished 3D Secure attempt is
    # reported, not replaced by the new card. The customer finishes that card's 3D Secure; the
    # new card is never charged.
    assert pay(customer, order_id, "fake_3ds_lost_answer").status_code == 503
    response = pay(customer, order_id, "fake_visa").json()
    assert (response["status"], bool(response["client_secret"])) == ("requires_action", True)
    assert sql("SELECT status FROM payments") == [("requires_action",)]
    assert provider(customer).confirm_calls == 1


def test_an_unknown_token_asks_for_the_card_again(customer: TestClient, order_id: str) -> None:
    response = pay(customer, order_id, "ctok_expired")
    assert response.status_code == 400
    assert response.json()["error"] == {
        "code": "invalid_payment_token",
        "message": "Your card details expired. Enter them again.",
    }


def test_someone_elses_order_is_not_found(customer: TestClient, order_id: str, sql: Sql) -> None:
    sql("INSERT INTO users (email, password_hash) VALUES ('other@example.com', 'x')")
    sql("UPDATE orders SET user_id = (SELECT id FROM users WHERE email = 'other@example.com')")

    response = pay(customer, order_id)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "order_not_found"
    assert provider(customer).confirm_calls == 0


def test_paying_needs_a_login_and_a_csrf_token(client: TestClient) -> None:
    url = "/api/orders/00000000-0000-0000-0000-000000000000/pay"
    body = {"confirmation_token": "fake_visa"}
    assert client.post(url, json=body).status_code == 401
    signup(client)
    assert client.post(url, json=body).status_code == 403


def get_order(client: TestClient, order_id: str) -> Any:
    return client.get(f"/api/orders/{order_id}")


def test_the_customer_sees_the_order_as_it_was_sold(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    sql("UPDATE products SET price_cents = price_cents * 2")  # prices change after the sale

    response = get_order(customer, order_id)

    assert response.status_code == 200
    order = response.json()
    assert (order["status"], order["total_cents"], order["currency"]) == (
        "pending_payment",
        7450,
        "USD",
    )
    assert [(i["title"], i["quantity"], i["unit_price_cents"]) for i in order["items"]] == [
        ("lamp", 1, 4000),
        ("mug", 2, 1500),
    ]
    [shipment] = order["shipments"]
    assert (shipment["recipient_name"], shipment["country"], shipment["shipping_cents"]) == (
        "Sam Rivera",
        "PH",
        2200,
    )


def test_the_status_follows_the_payment(customer: TestClient, order_id: str, sql: Sql) -> None:
    pay(customer, order_id, "fake_3ds")
    assert get_order(customer, order_id).json()["status"] == "requires_action"
    sql("UPDATE orders SET status = 'paid'")  # what the webhook worker does after 3D Secure
    assert get_order(customer, order_id).json()["status"] == "paid"


def test_an_order_is_only_visible_to_its_customer(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    sql("INSERT INTO users (email, password_hash) VALUES ('other@example.com', 'x')")
    sql("UPDATE orders SET user_id = (SELECT id FROM users WHERE email = 'other@example.com')")
    response = get_order(customer, order_id)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "order_not_found"
    # The same answer as an order that doesn't exist at all.
    assert get_order(customer, "00000000-0000-0000-0000-000000000000").status_code == 404


def test_reading_an_order_needs_a_login(client: TestClient) -> None:
    assert get_order(client, "00000000-0000-0000-0000-000000000000").status_code == 401


# Idempotency-Key: a retry after a lost response gets the first answer, never a second charge.


def test_the_same_key_twice_charges_once_and_answers_the_same(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    first = pay(customer, order_id, key="k-1")
    retry = pay(customer, order_id, key="k-1")  # the app resends: the first response was lost

    assert first.status_code == retry.status_code == 200
    assert retry.json() == first.json()  # the saved answer, not "order_not_payable"
    assert first.json()["status"] == "paid"
    assert provider(customer).confirm_calls == 1
    assert sql("SELECT count(*) FROM payments") == [(1,)]
    assert sql("SELECT key, response_status FROM idempotency_keys") == [("k-1", 200)]


def test_a_decline_is_replayed_too(customer: TestClient, order_id: str) -> None:
    first = pay(customer, order_id, "fake_declined", key="k-1")
    retry = pay(customer, order_id, "fake_declined", key="k-1")
    assert retry.json() == first.json()
    assert retry.json()["status"] == "declined"
    assert provider(customer).confirm_calls == 1


def test_a_key_reused_for_a_different_request_is_refused(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    pay(customer, order_id, "fake_declined", key="k-1")

    other_card = pay(customer, order_id, "fake_visa", key="k-1")

    assert other_card.status_code == 409
    assert other_card.json()["error"]["code"] == "idempotency_key_reused"
    assert provider(customer).confirm_calls == 1
    assert sql("SELECT status FROM orders") == [("declined",)]


def test_without_a_key_a_retry_is_refused_as_before(customer: TestClient, order_id: str) -> None:
    assert pay(customer, order_id).status_code == 200
    assert pay(customer, order_id).json()["error"]["code"] == "order_not_payable"


def test_errors_are_not_saved_so_the_retry_really_retries(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    # Stripe was down: nothing happened, so the retry with the same key must try again.
    assert pay(customer, order_id, "fake_unavailable", key="k-1").status_code == 503
    assert sql("SELECT count(*) FROM idempotency_keys") == [(0,)]
    assert pay(customer, order_id, "fake_unavailable", key="k-1").status_code == 503


def test_keys_belong_to_one_customer(customer: TestClient, order_id: str, sql: Sql) -> None:
    # Another customer already used "k-1"; its saved answer must never reach this customer.
    sql("INSERT INTO users (email, password_hash) VALUES ('other@example.com', 'x')")
    sql(
        "INSERT INTO idempotency_keys (user_id, key, request_hash, response_status,"
        " response_body, created_at) SELECT id, 'k-1', 'h', 200, '{\"secret\": true}', now()"
        " FROM users WHERE email = 'other@example.com'"
    )

    response = pay(customer, order_id, key="k-1")

    assert response.json()["status"] == "paid"  # this customer's own payment, run for real
    assert provider(customer).confirm_calls == 1
    assert sql("SELECT count(*) FROM idempotency_keys") == [(2,)]


def test_an_expired_key_counts_as_new(customer: TestClient, order_id: str, sql: Sql) -> None:
    pay(customer, order_id, "fake_declined", key="k-1")
    sql("UPDATE idempotency_keys SET created_at = created_at - interval '25 hours'")
    [(address_id,)] = sql("SELECT id::text FROM addresses")
    retry_order = checkout(customer, address_id).json()["id"]

    response = pay(customer, retry_order, key="k-1")  # same key, a day later, a new order

    assert response.json()["status"] == "paid"
    assert provider(customer).confirm_calls == 2
    assert sql("SELECT count(*) FROM idempotency_keys") == [(1,)]  # replaced, not duplicated


@pytest.mark.parametrize("key", ["", "k" * 256])
def test_a_key_must_be_1_to_255_characters(customer: TestClient, order_id: str, key: str) -> None:
    response = pay(customer, order_id, key=key)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_idempotency_key"
    assert provider(customer).confirm_calls == 0


def test_a_fake_card_with_a_suffix_is_a_card_of_its_own(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    fake = provider(customer)
    shared = asyncio.run(fake.card_preview("fake_visa"))
    mine = asyncio.run(fake.card_preview("fake_visa.a1b2c3d4"))
    assert (mine.brand, mine.country, mine.funding) == (
        shared.brand,
        shared.country,
        shared.funding,
    )
    assert (shared.fingerprint, mine.fingerprint) == ("fp_visa", "fp_visa_a1b2c3d4")
    for bad in ("fake_visa.", "fake_visa.no spaces", "fake_nope.a1"):
        with pytest.raises(InvalidPaymentToken):
            asyncio.run(fake.card_preview(bad))
    assert pay(customer, order_id, card="fake_visa.a1b2c3d4").json()["status"] == "paid"


def test_the_fake_holds_money_with_manual_capture_and_takes_it_once() -> None:
    fake = FakeProvider()

    async def hold(card: str = "fake_visa") -> tuple[str, Any]:
        payment_id = await fake.create_payment(
            amount_cents=5000, currency="USD", order_id=uuid.uuid4(), idempotency_key=card
        )
        result = await fake.confirm(
            provider_payment_id=payment_id, confirmation_token=card, capture="manual"
        )
        return payment_id, result

    payment_id, result = asyncio.run(hold())
    assert result.status == "authorized"
    again = asyncio.run(fake.confirm(provider_payment_id=payment_id, confirmation_token="fake_3ds"))
    assert (again.status, again.earlier_attempt) == ("authorized", True)  # never charged twice
    assert asyncio.run(fake.capture(provider_payment_id=payment_id)) == "succeeded"
    assert asyncio.run(fake.capture(provider_payment_id=payment_id)) == "succeeded"
    assert fake.capture_calls == 1

    released, _ = asyncio.run(hold("fake_visa.b"))
    assert asyncio.run(fake.cancel(provider_payment_id=released)) == "canceled"  # hold released

    expired, _ = asyncio.run(hold("fake_visa.c"))
    fake.expire_hold(expired)
    assert asyncio.run(fake.capture(provider_payment_id=expired)) == "canceled"

    bank, result = asyncio.run(hold("fake_3ds"))
    assert result.status == "requires_action"
    fake.finish_3d_secure(bank)
    assert asyncio.run(fake.capture(provider_payment_id=bank)) == "succeeded"
