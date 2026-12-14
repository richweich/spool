"""StripeProvider's translation of Stripe's answers, with a stub in place of the network.

The real sandbox is exercised by test_store_api_stripe_sandbox.py (opt-in, needs a key). These
tests pin down the mapping: which Stripe response becomes which outcome or exception.
"""

import asyncio
import uuid
from typing import Any, cast

import pytest
import stripe
from pydantic import SecretStr, ValidationError

from store_api.payments import (
    CardPreview,
    InvalidPaymentToken,
    PaymentProviderUnavailable,
    PaymentResult,
)
from store_api.settings import Settings
from store_api.stripe_provider import StripeProvider

# stripe-python builds its errors with untyped constructors; calling them through Any keeps
# mypy strict everywhere else.
errors: Any = stripe
ORDER = uuid.UUID("00000000-0000-0000-0000-0000000000a1")


class _Stub:
    """Stands in for StripeClient: `v1.payment_intents.create_async` and
    `v1.confirmation_tokens.retrieve_async` return or raise what the test says."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[tuple[Any, Any]] = []
        self.v1 = self
        self.payment_intents = self
        self.confirmation_tokens = self

    async def _respond(self, params: Any, options: Any = None) -> Any:
        self.calls.append((params, options))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    create_async = retrieve_async = _respond


def provider(answer: Any) -> tuple[StripeProvider, _Stub]:
    stub = _Stub(answer)
    return StripeProvider(cast(stripe.StripeClient, stub)), stub


def intent(status: str, **fields: Any) -> stripe.PaymentIntent:
    return stripe.PaymentIntent.construct_from(
        {"id": "pi_1", "object": "payment_intent", "status": status, **fields}, "sk_test_x"
    )


def card_error(decline_code: str | None) -> Exception:
    body = {
        "error": {
            "type": "card_error",
            "code": "card_declined",
            "decline_code": decline_code,
            "payment_intent": {"id": "pi_declined", "object": "payment_intent"},
        }
    }
    error: Exception = errors.CardError(
        "declined", None, "card_declined", http_status=402, json_body=body
    )
    return error


def missing_token() -> Exception:
    error: Exception = errors.InvalidRequestError(
        "No such confirmationtoken", "confirmation_token", code="resource_missing"
    )
    return error


async def confirm(stripe_provider: StripeProvider) -> PaymentResult:
    return await stripe_provider.confirm(
        confirmation_token="ctoken_1",
        amount_cents=7450,
        currency="USD",
        order_id=ORDER,
        idempotency_key=f"order-{ORDER}",
    )


def test_confirm_sends_one_card_only_confirm_call_keyed_by_the_order() -> None:
    stripe_provider, stub = provider(intent("succeeded"))

    assert asyncio.run(confirm(stripe_provider)) == PaymentResult("succeeded", "pi_1")

    [(params, options)] = stub.calls
    assert params == {
        "amount": 7450,
        "currency": "usd",
        "confirm": True,
        "confirmation_token": "ctoken_1",
        "allowed_payment_method_types": ["card"],
        "metadata": {"order_id": str(ORDER)},
    }
    assert options == {"idempotency_key": f"order-{ORDER}"}


def test_3d_secure_returns_the_client_secret() -> None:
    stripe_provider, _ = provider(intent("requires_action", client_secret="pi_1_secret_x"))
    assert asyncio.run(confirm(stripe_provider)) == PaymentResult(
        "requires_action", "pi_1", client_secret="pi_1_secret_x"
    )


@pytest.mark.parametrize(
    ("decline_code", "stored"),
    [("insufficient_funds", "insufficient_funds"), (None, "card_declined")],
)
def test_a_card_error_is_a_decline_with_its_reason(decline_code: str | None, stored: str) -> None:
    stripe_provider, _ = provider(card_error(decline_code))
    assert asyncio.run(confirm(stripe_provider)) == PaymentResult(
        "declined", "pi_declined", decline_code=stored
    )


@pytest.mark.parametrize(
    "error",
    [
        errors.APIConnectionError("timed out"),
        stripe.APIError("server error", http_status=500),
        stripe.RateLimitError("slow down", http_status=429),
    ],
)
def test_stripe_not_answering_is_unavailable(error: Exception) -> None:
    stripe_provider, _ = provider(error)
    with pytest.raises(PaymentProviderUnavailable):
        asyncio.run(confirm(stripe_provider))
    with pytest.raises(PaymentProviderUnavailable):
        asyncio.run(stripe_provider.card_preview("ctoken_1"))


def test_an_unknown_token_is_invalid() -> None:
    stripe_provider, _ = provider(missing_token())
    with pytest.raises(InvalidPaymentToken):
        asyncio.run(stripe_provider.card_preview("ctoken_gone"))
    with pytest.raises(InvalidPaymentToken):
        asyncio.run(confirm(stripe_provider))


def test_other_invalid_requests_are_our_bug_and_raise() -> None:
    stripe_provider, _ = provider(errors.InvalidRequestError("bad amount", "amount"))
    with pytest.raises(stripe.InvalidRequestError):
        asyncio.run(confirm(stripe_provider))


def test_the_preview_keeps_only_what_the_store_needs() -> None:
    token = stripe.ConfirmationToken.construct_from(
        {
            "id": "ctoken_1",
            "object": "confirmation_token",
            "payment_method_preview": {
                "type": "card",
                "card": {
                    "brand": "visa",
                    "country": "PH",
                    "funding": "debit",
                    "fingerprint": "Xt5EWLLDS7FJjR1c",
                    "last4": "4242",
                },
            },
        },
        "sk_test_x",
    )
    stripe_provider, _ = provider(token)
    assert asyncio.run(stripe_provider.card_preview("ctoken_1")) == CardPreview(
        "visa", "PH", "debit", "Xt5EWLLDS7FJjR1c"
    )


def settings(**overrides: Any) -> Settings:
    return Settings(
        db_host="db",
        db_password=SecretStr("pw"),
        identifier_hmac_key=SecretStr("k"),
        **overrides,
    )


@pytest.mark.parametrize("key", ["sk_live_abc", "rk_live_abc", "pk_test_abc", "whatever"])
def test_only_a_sandbox_secret_key_is_accepted(key: str) -> None:
    with pytest.raises(ValidationError, match="sandbox key"):
        settings(payment_provider="stripe", stripe_secret_key=SecretStr(key))
    with pytest.raises(ValueError, match="sandbox keys only"):
        StripeProvider.from_secret_key(key)


@pytest.mark.parametrize("key", ["pk_live_abc", "sk_test_abc", "whatever"])
def test_only_a_sandbox_publishable_key_is_accepted(key: str) -> None:
    with pytest.raises(ValidationError, match="sandbox key"):
        settings(payment_provider="fake", stripe_publishable_key=key)


SANDBOX_KEYS = {
    "stripe_secret_key": SecretStr("sk_test_abc"),
    "stripe_publishable_key": "pk_test_abc",
    "stripe_webhook_secret": SecretStr("whsec_abc"),
}


def test_the_stripe_provider_needs_all_three_keys() -> None:
    for missing in [None, SecretStr("")]:
        with pytest.raises(ValidationError, match="needs stripe_secret_key"):
            settings(**{**SANDBOX_KEYS, "payment_provider": "stripe", "stripe_secret_key": missing})
    for blank in [None, ""]:
        with pytest.raises(ValidationError, match="needs stripe_publishable_key"):
            settings(
                **{**SANDBOX_KEYS, "payment_provider": "stripe", "stripe_publishable_key": blank}
            )
    with pytest.raises(ValidationError, match="needs stripe_webhook_secret"):
        settings(**{**SANDBOX_KEYS, "payment_provider": "stripe", "stripe_webhook_secret": None})
    assert settings(payment_provider="stripe", **SANDBOX_KEYS)
    # Compose passes the variables through even when blank: fine for the fake provider.
    assert settings(
        payment_provider="fake",
        stripe_secret_key=SecretStr(""),
        stripe_publishable_key="",
        stripe_webhook_secret=SecretStr(""),
    )
