"""StripeProvider against the real Stripe sandbox. Opt-in: `make stripe-check`, which reads
STORE_STRIPE_SECRET_KEY (sk_test_...) from .env. Not run by `make test` or CI (no key there).

ConfirmationTokens normally come from Stripe.js in the browser. Stripe's test helper makes
them on the server from a test PaymentMethod, the same way the simulator's bots will (S7).
"""

import asyncio
import os
import uuid
from typing import Any

import pytest
import stripe

from store_api.payment_events import DISPUTED
from store_api.payments import CardPreview, InvalidPaymentToken, PaymentResult
from store_api.stripe_provider import StripeProvider

pytestmark = pytest.mark.stripe_sandbox


def _key() -> str:
    key = os.environ.get("STORE_STRIPE_SECRET_KEY")
    if not key:
        pytest.fail("Set STORE_STRIPE_SECRET_KEY=sk_test_... in .env and run `make stripe-check`.")
    return key


def _provider() -> StripeProvider:
    return StripeProvider.from_secret_key(_key())


async def _token(payment_method: str) -> str:
    helper = stripe.StripeClient(_key(), http_client=stripe.HTTPXClient())
    token = await helper.v1.test_helpers.confirmation_tokens.create_async(
        params={"payment_method": payment_method}
    )
    return token.id


async def _new_payment(provider: StripeProvider, order_id: uuid.UUID | None = None) -> str:
    order_id = order_id or uuid.uuid4()
    return await provider.create_payment(
        amount_cents=4500, currency="USD", order_id=order_id, idempotency_key=f"payment-{order_id}"
    )


async def _pay(*payment_methods: str) -> list[PaymentResult]:
    """One payment, confirmed with each card in turn (a retry with another card)."""
    return await _pay_on(_provider(), *payment_methods)


async def _pay_on(provider: StripeProvider, *payment_methods: str) -> list[PaymentResult]:
    payment_id = await _new_payment(provider)
    return [
        await provider.confirm(provider_payment_id=payment_id, confirmation_token=await _token(pm))
        for pm in payment_methods
    ]


async def _received(payment_id: str) -> int:
    client = stripe.StripeClient(_key(), http_client=stripe.HTTPXClient())
    intent = await client.v1.payment_intents.retrieve_async(payment_id)
    return intent.amount_received or 0


def test_a_good_card_succeeds() -> None:
    async def run() -> tuple[CardPreview, list[PaymentResult]]:
        return await _provider().card_preview(await _token("pm_card_visa")), await _pay(
            "pm_card_visa"
        )

    preview, [result] = asyncio.run(run())
    assert (preview.brand, preview.country, preview.funding) == ("visa", "US", "credit")
    assert preview.fingerprint
    assert (result.status, result.earlier_attempt) == ("succeeded", False)
    assert result.provider_payment_id.startswith("pi_")


@pytest.mark.parametrize(
    ("payment_method", "reason"),
    [
        ("pm_card_visa_chargeDeclined", "generic_decline"),
        ("pm_card_visa_chargeDeclinedInsufficientFunds", "insufficient_funds"),
    ],
)
def test_a_declined_card_is_a_decline_with_its_reason(payment_method: str, reason: str) -> None:
    [result] = asyncio.run(_pay(payment_method))
    assert (result.status, result.decline_code) == ("declined", reason)
    assert result.provider_payment_id.startswith("pi_")


def test_3d_secure_needs_the_browser() -> None:
    [result] = asyncio.run(_pay("pm_card_threeDSecure2Required"))
    assert result.status == "requires_action"
    assert result.client_secret and result.client_secret.startswith(result.provider_payment_id)


def test_one_key_creates_one_payment() -> None:
    async def run() -> tuple[str, str]:
        # Same order, same request (Stripe refuses one key with different parameters).
        provider, order_id = _provider(), uuid.uuid4()
        return await _new_payment(provider, order_id), await _new_payment(provider, order_id)

    first, again = asyncio.run(run())
    assert first == again


def test_the_same_card_twice_is_one_charge() -> None:
    async def run() -> tuple[PaymentResult, PaymentResult, int]:
        provider = _provider()
        payment_id, token = await _new_payment(provider), await _token("pm_card_visa")
        first = await provider.confirm(provider_payment_id=payment_id, confirmation_token=token)
        again = await provider.confirm(provider_payment_id=payment_id, confirmation_token=token)
        return first, again, await _received(payment_id)

    first, again, received = asyncio.run(run())
    assert first == again  # the same request, answered again
    assert received == 4500


def test_after_a_decline_another_card_pays_the_same_payment() -> None:
    declined, paid = asyncio.run(_pay("pm_card_visa_chargeDeclined", "pm_card_visa"))
    assert (declined.status, paid.status) == ("declined", "succeeded")
    assert paid.provider_payment_id == declined.provider_payment_id
    assert not paid.earlier_attempt


def test_after_a_success_another_card_is_not_charged() -> None:
    # The lost-answer case (ADR-0015): the first card went through, the customer retries.
    async def run() -> tuple[list[PaymentResult], int]:
        results = await _pay("pm_card_visa", "pm_card_mastercard")
        return results, await _received(results[0].provider_payment_id)

    [first, retry], received = asyncio.run(run())
    assert first.status == "succeeded"
    assert (retry.status, retry.earlier_attempt) == ("succeeded", True)
    assert received == 4500  # charged once


def test_while_3d_secure_waits_another_card_gets_the_waiting_attempt() -> None:
    # A confirm that sets capture_method can't replace an unfinished 3D Secure attempt (checked
    # 2027-01-01; without capture_method Stripe lets the new card replace it): the waiting
    # attempt is reported, and the new card is never charged.
    async def run() -> tuple[list[PaymentResult], int]:
        results = await _pay("pm_card_threeDSecure2Required", "pm_card_visa")
        return results, await _received(results[0].provider_payment_id)

    [waiting, retry], received = asyncio.run(run())
    assert waiting.status == "requires_action"
    assert (retry.status, retry.earlier_attempt) == ("requires_action", True)
    assert retry.client_secret == waiting.client_secret
    assert received == 0


def test_an_unknown_token_is_invalid() -> None:
    with pytest.raises(InvalidPaymentToken):
        asyncio.run(_provider().card_preview("ctoken_doesnotexist"))


def test_a_payment_canceled_before_any_card_can_never_be_charged() -> None:
    # Checkout replacing an order whose /pay failed before confirming (ADR-0017).
    async def run() -> tuple[str, str, int]:
        provider = _provider()
        payment_id = await _new_payment(provider)
        outcome = await provider.cancel(provider_payment_id=payment_id)
        again = await provider.cancel(provider_payment_id=payment_id)  # a lost answer, retried
        with pytest.raises(RuntimeError, match="canceled"):
            # Stripe refuses the confirm; we look the intent up and find it canceled.
            await provider.confirm(
                provider_payment_id=payment_id, confirmation_token=await _token("pm_card_visa")
            )
        return outcome, again, await _received(payment_id)

    outcome, again, received = asyncio.run(run())
    assert (outcome, again, received) == ("canceled", "canceled", 0)


def test_canceling_a_payment_that_succeeded_reports_the_success() -> None:
    # The lost-answer case: the first card went through, the customer checks out again.
    async def run() -> tuple[str, int]:
        provider = _provider()
        [paid] = await _pay_on(provider, "pm_card_visa")
        outcome = await provider.cancel(provider_payment_id=paid.provider_payment_id)
        return outcome, await _received(paid.provider_payment_id)

    assert asyncio.run(run()) == ("succeeded", 4500)  # still charged once, and we know it


@pytest.mark.parametrize(
    "payment_method", ["pm_card_visa_chargeDeclined", "pm_card_threeDSecure2Required"]
)
def test_a_declined_or_waiting_payment_can_be_canceled(payment_method: str) -> None:
    async def run() -> tuple[str, int]:
        provider = _provider()
        [attempt] = await _pay_on(provider, payment_method)
        outcome = await provider.cancel(provider_payment_id=attempt.provider_payment_id)
        return outcome, await _received(attempt.provider_payment_id)

    assert asyncio.run(run()) == ("canceled", 0)


@pytest.mark.parametrize(
    ("card", "is_dispute"),
    [("pm_card_createDispute", True), ("pm_card_createDisputeInquiry", False)],
)
def test_dispute_events_look_like_the_worker_expects(card: str, is_dispute: bool) -> None:
    """The dispute test events are written by hand; this is where they are held against Stripe's."""

    async def run() -> tuple[str, dict[str, Any]]:
        provider = _provider()
        payment_id = await _new_payment(provider)
        token = await _token(card)
        await provider.confirm(provider_payment_id=payment_id, confirmation_token=token)
        client = stripe.StripeClient(_key(), http_client=stripe.HTTPXClient())
        for _ in range(60):  # Stripe opens the dispute a moment after the payment
            events = await client.v1.events.list_async(
                params={"type": "charge.dispute.created", "limit": 20}
            )
            for event in events.data:
                dispute = event.to_dict()["data"]["object"]
                if dispute["payment_intent"] == payment_id:
                    return payment_id, dispute
            await asyncio.sleep(1)
        raise AssertionError("no dispute event after a minute")

    payment_id, dispute = asyncio.run(run())
    assert dispute["payment_intent"] == payment_id
    assert dispute["status"] == ("needs_response" if is_dispute else "warning_needs_response")
    assert (dispute["status"] in DISPUTED) is is_dispute


def test_manual_capture_holds_then_takes_the_money_once() -> None:
    async def run() -> tuple[PaymentResult, int, str, str, int]:
        provider = _provider()
        payment_id = await _new_payment(provider)
        held = await provider.confirm(
            provider_payment_id=payment_id,
            confirmation_token=await _token("pm_card_visa"),
            capture="manual",
        )
        before = await _received(payment_id)
        first = await provider.capture(provider_payment_id=payment_id)
        again = await provider.capture(provider_payment_id=payment_id)  # a lost answer, retried
        return held, before, first, again, await _received(payment_id)

    held, before, first, again, after = asyncio.run(run())
    assert held.status == "authorized"
    assert (before, first, again, after) == (0, "succeeded", "succeeded", 4500)


def test_canceling_a_hold_releases_it_and_it_cant_be_captured() -> None:
    async def run() -> tuple[str, str]:
        provider = _provider()
        payment_id = await _new_payment(provider)
        await provider.confirm(
            provider_payment_id=payment_id,
            confirmation_token=await _token("pm_card_visa"),
            capture="manual",
        )
        return (
            await provider.cancel(provider_payment_id=payment_id),
            await provider.capture(provider_payment_id=payment_id),
        )

    assert asyncio.run(run()) == ("canceled", "canceled")


def test_a_refund_event_names_its_payment_amount_and_reason() -> None:
    """What `payment_events` reads from `refund.created`: one event per refund, with the refund's
    own amount (not the charge's running total) and the PaymentIntent it gives back."""

    async def run() -> tuple[str, list[dict[str, Any]]]:
        provider = _provider()
        payment_id = await _new_payment(provider)
        await provider.confirm(
            provider_payment_id=payment_id, confirmation_token=await _token("pm_card_visa")
        )
        client = stripe.StripeClient(_key(), http_client=stripe.HTTPXClient())
        await client.v1.refunds.create_async(
            params={"payment_intent": payment_id, "amount": 1000, "reason": "duplicate"}
        )
        await client.v1.refunds.create_async(params={"payment_intent": payment_id})  # the rest
        for _ in range(30):
            events = await client.v1.events.list_async(
                params={"type": "refund.created", "limit": 20}
            )
            refunds = [
                event.to_dict()["data"]["object"]
                for event in events.data
                if event.to_dict()["data"]["object"]["payment_intent"] == payment_id
            ]
            if len(refunds) == 2:
                return payment_id, sorted(refunds, key=lambda refund: refund["amount"])
            await asyncio.sleep(1)
        raise AssertionError("no refund events after 30 seconds")

    payment_id, refunds = asyncio.run(run())
    assert [(r["amount"], r["currency"], r["reason"]) for r in refunds] == [
        (1000, "usd", "duplicate"),
        (3500, "usd", None),
    ]
    assert {r["payment_intent"] for r in refunds} == {payment_id}
    assert all(r["id"].startswith("re_") for r in refunds)
