"""StripeProvider against the real Stripe sandbox. Opt-in: `make stripe-check`, which reads
STORE_STRIPE_SECRET_KEY (sk_test_...) from .env. Not run by `make test` or CI (no key there).

ConfirmationTokens normally come from Stripe.js in the browser. Stripe's test helper makes
them on the server from a test PaymentMethod, the same way the simulator's bots will (S7).
"""

import asyncio
import os
import uuid

import pytest
import stripe

from store_api.payments import CardPreview, InvalidPaymentToken, PaymentResult
from store_api.stripe_provider import StripeProvider

pytestmark = pytest.mark.stripe_sandbox


def _key() -> str:
    key = os.environ.get("STORE_STRIPE_SECRET_KEY")
    if not key:
        pytest.fail("Set STORE_STRIPE_SECRET_KEY=sk_test_... in .env and run `make stripe-check`.")
    return key


async def _pay(payment_method: str, pay_twice: bool = False) -> tuple[CardPreview, PaymentResult]:
    key = _key()
    helper = stripe.StripeClient(key, http_client=stripe.HTTPXClient())
    token = await helper.v1.test_helpers.confirmation_tokens.create_async(
        params={"payment_method": payment_method}
    )
    provider = StripeProvider.from_secret_key(key)
    preview = await provider.card_preview(token.id)
    order_id = uuid.uuid4()
    results = [
        await provider.confirm(
            confirmation_token=token.id,
            amount_cents=4500,
            currency="USD",
            order_id=order_id,
            idempotency_key=f"order-{order_id}",
        )
        for _ in range(2 if pay_twice else 1)
    ]
    assert len(set(results)) == 1, "the same idempotency key must give the same payment"
    return preview, results[0]


def test_a_good_card_succeeds() -> None:
    preview, result = asyncio.run(_pay("pm_card_visa"))
    assert (preview.brand, preview.country, preview.funding) == ("visa", "US", "credit")
    assert preview.fingerprint
    assert result.status == "succeeded"
    assert result.provider_payment_id.startswith("pi_")


@pytest.mark.parametrize(
    ("payment_method", "reason"),
    [
        ("pm_card_visa_chargeDeclined", "generic_decline"),
        ("pm_card_visa_chargeDeclinedInsufficientFunds", "insufficient_funds"),
    ],
)
def test_a_declined_card_is_a_decline_with_its_reason(payment_method: str, reason: str) -> None:
    _, result = asyncio.run(_pay(payment_method))
    assert (result.status, result.decline_code) == ("declined", reason)
    assert result.provider_payment_id.startswith("pi_")


def test_3d_secure_needs_the_browser() -> None:
    _, result = asyncio.run(_pay("pm_card_threeDSecure2Required"))
    assert result.status == "requires_action"
    assert result.client_secret and result.client_secret.startswith(result.provider_payment_id)


def test_paying_twice_with_one_key_charges_once() -> None:
    _, result = asyncio.run(_pay("pm_card_visa", pay_twice=True))
    assert result.status == "succeeded"


def test_an_unknown_token_is_invalid() -> None:
    with pytest.raises(InvalidPaymentToken):
        asyncio.run(StripeProvider.from_secret_key(_key()).card_preview("ctoken_doesnotexist"))
