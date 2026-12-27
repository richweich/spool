"""Checking out again replaces an order that isn't paid yet (ADR-0011), and cancels its payment on
the provider's side first (ADR-0017), with the FakeProvider and real Postgres.

The web's "Place order" always checks out, then pays. So after an error the customer's retry is a
new checkout, which replaces the order whose payment may already have been charged.
"""

from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_checkout import checkout, customer
from test_store_api_pay import order_id, pay, provider

__all__ = ["customer", "order_id"]  # fixtures, imported so pytest finds them here too
pytestmark = pytest.mark.integration


def again(client: TestClient, sql: Sql) -> Any:
    """ "Place order" once more: a new checkout of the same cart, to the same address."""
    [(address_id,)] = sql("SELECT id::text FROM addresses")
    return checkout(client, address_id)


def payments(sql: Sql) -> list[tuple[str, str | None]]:
    return sql(
        "SELECT o.status, p.status FROM orders o LEFT JOIN payments p ON p.order_id = o.id"
        " ORDER BY o.created_at"
    )


def test_after_a_lost_answer_the_retry_charges_nothing_more(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    # The card was charged, but the answer never arrived: the customer saw "try again".
    assert pay(customer, order_id, "fake_lost_answer").status_code == 503

    retry = again(customer, sql)

    assert retry.status_code == 409
    assert retry.json()["error"]["code"] == "order_paid"
    assert payments(sql) == [("paid", "succeeded")]  # no second order, no second payment
    assert provider(customer).confirm_calls == 1
    assert sql("SELECT status FROM carts") == [("checked_out",)]
    assert sql("SELECT kind FROM emails") == [("order_confirmation",)]
    assert sql("SELECT used FROM promo_codes") == [(1,)]  # spent, not given back


def test_a_payment_that_was_never_charged_is_canceled_and_the_order_replaced(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    assert pay(customer, order_id, "fake_unavailable").status_code == 503  # nothing charged

    retry = again(customer, sql)
    assert retry.status_code == 201, retry.text
    assert payments(sql) == [("canceled", "canceled"), ("pending_payment", None)]
    assert sql("SELECT used FROM promo_codes") == [(1,)]  # given back, then reserved again

    assert pay(customer, retry.json()["id"]).json()["status"] == "paid"
    assert payments(sql) == [("canceled", "canceled"), ("paid", "succeeded")]


def test_an_abandoned_3d_secure_no_longer_blocks_the_cart(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    # The customer closed the tab during the bank's check: Stripe sends no event for that.
    waiting = pay(customer, order_id, "fake_3ds").json()
    assert waiting["status"] == "requires_action"

    assert again(customer, sql).status_code == 201
    assert payments(sql) == [("canceled", "canceled"), ("pending_payment", None)]
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
    with pytest.raises(RuntimeError, match="waiting for 3D Secure"):
        provider(customer).finish_3d_secure(payment_id)  # too late: it can't be charged now


def test_a_3d_secure_passed_before_its_webhook_is_paid_not_replaced(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    pay(customer, order_id, "fake_3ds")
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
    provider(customer).finish_3d_secure(payment_id)  # the webhook is still on its way

    retry = again(customer, sql)

    assert retry.json()["error"]["code"] == "order_paid"
    assert payments(sql) == [("paid", "succeeded")]


def test_when_the_provider_is_down_the_old_order_is_kept(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    pay(customer, order_id, "fake_lost_answer")
    provider(customer).down = True

    retry = again(customer, sql)

    assert retry.status_code == 503
    assert retry.json()["error"]["code"] == "payment_unavailable"
    assert payments(sql) == [("pending_payment", "pending")]  # nothing replaced, nothing lost
    provider(customer).down = False
    assert again(customer, sql).json()["error"]["code"] == "order_paid"


def test_an_order_without_a_payment_is_replaced_without_asking_the_provider(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    provider(customer).down = True  # not needed: nothing exists on the provider's side yet
    assert again(customer, sql).status_code == 201
    assert payments(sql) == [("canceled", None), ("pending_payment", None)]


def test_paying_a_replaced_order_is_refused(customer: TestClient, order_id: str, sql: Sql) -> None:
    newer = again(customer, sql).json()["id"]

    stale = pay(customer, order_id)

    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "order_canceled"
    assert pay(customer, newer).json()["status"] == "paid"


def test_an_order_in_review_is_still_not_replaced(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    sql("UPDATE orders SET status = 'in_review'")  # S6: authorized, waiting for a person
    assert again(customer, sql).json()["error"]["code"] == "order_in_progress"
