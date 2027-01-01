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
    """Stands in for StripeClient: every `v1.payment_intents.*_async` and
    `v1.confirmation_tokens.retrieve_async` call takes the next answer and returns or raises it.
    One answer is reused for every call."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.v1 = self
        self.payment_intents = self
        self.confirmation_tokens = self

    def _call(self, name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        self.calls.append((name, args, kwargs))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def create_async(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("create", args, kwargs)

    async def confirm_async(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("confirm", args, kwargs)

    async def retrieve_async(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("retrieve", args, kwargs)

    async def cancel_async(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("cancel", args, kwargs)

    async def capture_async(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("capture", args, kwargs)


def provider(*answers: Any) -> tuple[StripeProvider, _Stub]:
    stub = _Stub(*answers)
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
            "payment_intent": {"id": "pi_1", "object": "payment_intent"},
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


def unexpected_state() -> Exception:
    error: Exception = errors.InvalidRequestError(
        "This PaymentIntent's state is incompatible", None, code="payment_intent_unexpected_state"
    )
    return error


async def confirm(stripe_provider: StripeProvider, card: str = "ctoken_1") -> PaymentResult:
    return await stripe_provider.confirm(provider_payment_id="pi_1", confirmation_token=card)


def test_create_makes_a_card_only_intent_without_a_card_keyed_by_the_order() -> None:
    stripe_provider, stub = provider(intent("requires_payment_method"))
    created = stripe_provider.create_payment(
        amount_cents=7450, currency="USD", order_id=ORDER, idempotency_key=f"payment-{ORDER}"
    )
    assert asyncio.run(created) == "pi_1"
    [(name, args, kwargs)] = stub.calls
    assert name == "create"
    assert args == (
        {
            "amount": 7450,
            "currency": "usd",
            "allowed_payment_method_types": ["card"],
            "metadata": {"order_id": str(ORDER)},
        },
    )
    assert kwargs == {"options": {"idempotency_key": f"payment-{ORDER}"}}


def test_confirm_charges_the_token_on_the_intent_keyed_by_both() -> None:
    stripe_provider, stub = provider(intent("succeeded"))

    assert asyncio.run(confirm(stripe_provider)) == PaymentResult("succeeded", "pi_1")

    [(name, args, kwargs)] = stub.calls
    params = {"confirmation_token": "ctoken_1", "capture_method": "automatic_async"}
    assert (name, args) == ("confirm", ("pi_1", params))
    assert kwargs == {"options": {"idempotency_key": "confirm-pi_1-ctoken_1-automatic"}}


def test_manual_capture_only_holds_the_money() -> None:
    stripe_provider, stub = provider(intent("requires_capture"))
    result = asyncio.run(
        stripe_provider.confirm(
            provider_payment_id="pi_1", confirmation_token="ctoken_1", capture="manual"
        )
    )
    assert result == PaymentResult("authorized", "pi_1")
    [(_, (_, params), kwargs)] = stub.calls
    assert params["capture_method"] == "manual"
    # Another decision on the same token is another request: a different key.
    assert kwargs == {"options": {"idempotency_key": "confirm-pi_1-ctoken_1-manual"}}


def test_capture_takes_the_held_money_without_a_fixed_key() -> None:
    stripe_provider, stub = provider(intent("succeeded"))
    assert asyncio.run(stripe_provider.capture(provider_payment_id="pi_1")) == "succeeded"
    assert stub.calls == [("capture", ("pi_1",), {})]


@pytest.mark.parametrize("status", ["succeeded", "canceled"])
def test_a_hold_that_cant_be_captured_reports_what_it_is(status: str) -> None:
    # Succeeded: an earlier capture's answer was lost. Canceled: the hold ran out.
    stripe_provider, stub = provider(unexpected_state(), intent(status))
    assert asyncio.run(stripe_provider.capture(provider_payment_id="pi_1")) == status
    assert [name for name, _, _ in stub.calls] == ["capture", "retrieve"]


def test_stripe_not_answering_a_capture_is_unavailable() -> None:
    stripe_provider, _ = provider(errors.APIConnectionError("timed out"))
    with pytest.raises(PaymentProviderUnavailable):
        asyncio.run(stripe_provider.capture(provider_payment_id="pi_1"))


def test_an_intent_in_another_state_after_capture_is_our_bug() -> None:
    stripe_provider, _ = provider(intent("requires_action"))
    with pytest.raises(RuntimeError, match="requires_action after capture"):
        asyncio.run(stripe_provider.capture(provider_payment_id="pi_1"))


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
        "declined", "pi_1", decline_code=stored
    )


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (intent("succeeded"), PaymentResult("succeeded", "pi_1", earlier_attempt=True)),
        (
            intent("requires_action", client_secret="pi_1_secret_x"),
            PaymentResult(
                "requires_action", "pi_1", client_secret="pi_1_secret_x", earlier_attempt=True
            ),
        ),
    ],
)
def test_an_intent_past_confirmation_reports_the_earlier_attempt(
    now: stripe.PaymentIntent, expected: PaymentResult
) -> None:
    # Another card after a lost answer: Stripe refuses to confirm again; we say what happened.
    stripe_provider, stub = provider(unexpected_state(), now)
    assert asyncio.run(confirm(stripe_provider, "ctoken_2")) == expected
    assert [name for name, _, _ in stub.calls] == ["confirm", "retrieve"]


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
    with pytest.raises(PaymentProviderUnavailable):
        asyncio.run(
            stripe_provider.create_payment(
                amount_cents=1, currency="USD", order_id=ORDER, idempotency_key="k"
            )
        )
    with pytest.raises(PaymentProviderUnavailable):
        asyncio.run(stripe_provider.cancel(provider_payment_id="pi_1"))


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


def test_cancel_cancels_without_a_fixed_key() -> None:
    stripe_provider, stub = provider(intent("canceled"))
    assert asyncio.run(stripe_provider.cancel(provider_payment_id="pi_1")) == "canceled"
    [(name, args, kwargs)] = stub.calls
    # A fixed idempotency key would replay a failed first answer to every retry.
    assert (name, args, kwargs) == ("cancel", ("pi_1",), {})


@pytest.mark.parametrize("status", ["succeeded", "canceled"])
def test_an_intent_that_cant_be_canceled_reports_what_it_is(status: str) -> None:
    # Succeeded: the lost-answer charge went through. Canceled: an earlier cancel's answer
    # was lost.
    stripe_provider, stub = provider(unexpected_state(), intent(status))
    assert asyncio.run(stripe_provider.cancel(provider_payment_id="pi_1")) == status
    assert [name for name, _, _ in stub.calls] == ["cancel", "retrieve"]


def test_stripe_not_answering_the_lookup_after_cancel_is_unavailable() -> None:
    stripe_provider, _ = provider(unexpected_state(), errors.APIConnectionError("timed out"))
    with pytest.raises(PaymentProviderUnavailable):
        asyncio.run(stripe_provider.cancel(provider_payment_id="pi_1"))


def test_an_intent_in_another_state_after_cancel_is_our_bug() -> None:
    stripe_provider, _ = provider(intent("processing"))
    with pytest.raises(RuntimeError, match="processing after cancel"):
        asyncio.run(stripe_provider.cancel(provider_payment_id="pi_1"))
