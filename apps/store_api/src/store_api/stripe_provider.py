"""`StripeProvider`: the PaymentProvider for Stripe's sandbox (stripe-python 17, async).

One API call per step (ADR-0015). `card_preview` retrieves the ConfirmationToken the browser
made; `create_payment` creates the order's PaymentIntent with no card; `confirm` confirms it with
the token. Cards only (`allowed_payment_method_types`), which never redirect: 3D Secure runs in a
Stripe.js modal driven by the client secret, so no `return_url` is needed.

A PaymentIntent that a decline sent back to `requires_payment_method` can be confirmed again
with another card. One that already succeeded can't: Stripe answers
`payment_intent_unexpected_state`, and we report what the intent already says.

`cancel` (ADR-0017) works on any intent that hasn't succeeded; once canceled, Stripe refuses every
later operation on it, so it can never be charged. On one that already succeeded, Stripe answers
`payment_intent_unexpected_state` again, and we report the success.

Stripe errors are translated into the provider's three outcomes and two exceptions, so nothing
outside this file knows Stripe's error classes.
"""

import uuid
from typing import Literal

import stripe
from stripe.params import PaymentIntentConfirmParams, PaymentIntentCreateParams

from store_api.payments import (
    CancelOutcome,
    Capture,
    CaptureOutcome,
    CardPreview,
    InvalidPaymentToken,
    PaymentProviderUnavailable,
    PaymentResult,
)

# Errors that say nothing about the card: Stripe didn't answer, failed, or asked us to slow
# down. The payment may exist anyway, so the caller keeps the order as it was.
_UNAVAILABLE = (stripe.APIConnectionError, stripe.APIError, stripe.RateLimitError)


def _is_bad_token(error: stripe.InvalidRequestError) -> bool:
    # Unknown, expired, or already used. Any other invalid request is our bug: let it raise.
    return error.code == "resource_missing" or error.param == "confirmation_token"


class StripeProvider:
    name: Literal["stripe"] = "stripe"

    def __init__(self, client: stripe.StripeClient) -> None:
        self._client = client

    @classmethod
    def from_secret_key(cls, secret_key: str) -> "StripeProvider":
        if not secret_key.startswith("sk_test_"):
            # Settings already refuse it; this guards any other way of building the provider.
            raise ValueError("Stripe sandbox keys only (sk_test_...)")
        return cls(
            stripe.StripeClient(
                secret_key,
                # Retries reuse the request's idempotency key, so they can't charge twice.
                max_network_retries=2,
                http_client=stripe.HTTPXClient(timeout=10),
            )
        )

    async def card_preview(self, confirmation_token: str) -> CardPreview:
        try:
            token = await self._client.v1.confirmation_tokens.retrieve_async(confirmation_token)
        except stripe.InvalidRequestError as error:
            if _is_bad_token(error):
                raise InvalidPaymentToken(confirmation_token) from error
            raise
        except _UNAVAILABLE as error:
            raise PaymentProviderUnavailable(str(error)) from error
        preview = token.payment_method_preview
        card = preview.card if preview is not None else None
        if card is None:  # not a card; the Payment Element only offers cards
            raise InvalidPaymentToken(confirmation_token)
        return CardPreview(
            brand=card.brand,
            country=card.country,
            funding=card.funding,
            fingerprint=card.fingerprint,
        )

    async def create_payment(
        self, *, amount_cents: int, currency: str, order_id: uuid.UUID, idempotency_key: str
    ) -> str:
        params: PaymentIntentCreateParams = {
            "amount": amount_cents,
            "currency": currency.lower(),
            # Cards only, like the web's Payment Element (no Link). Cards never redirect: 3D
            # Secure runs in Stripe.js's modal. (Stripe takes this or automatic_payment_methods.)
            "allowed_payment_method_types": ["card"],
            # Webhooks find the payment by its ID; the order ID helps a person in the Dashboard.
            "metadata": {"order_id": str(order_id)},
        }
        try:
            intent = await self._client.v1.payment_intents.create_async(
                params, options={"idempotency_key": idempotency_key}
            )
        except _UNAVAILABLE as error:
            raise PaymentProviderUnavailable(str(error)) from error
        return intent.id

    async def confirm(
        self, *, provider_payment_id: str, confirmation_token: str, capture: Capture = "automatic"
    ) -> PaymentResult:
        # capture_method on every confirm (not at creation): each card is decided on its own,
        # after the intent exists, and a retry may be decided differently. Stripe changes it only
        # in requires_payment_method or requires_confirmation (checked in the sandbox
        # 2027-01-01): while an earlier attempt waits for 3D Secure, the confirm is refused as
        # payment_intent_unexpected_state, and that attempt is reported (`_earlier_attempt`).
        # automatic_async is Stripe's default and what intents had before this was set.
        params: PaymentIntentConfirmParams = {
            "confirmation_token": confirmation_token,
            "capture_method": "manual" if capture == "manual" else "automatic_async",
        }
        key = f"confirm-{provider_payment_id}-{confirmation_token}-{capture}"
        try:
            intent = await self._client.v1.payment_intents.confirm_async(
                provider_payment_id,
                params,
                # The same token and capture on the same intent is the same request: a retry after
                # a timeout gets the first answer. Another token, or a different decision, is a
                # new attempt (reusing a key with other params is an error at Stripe).
                options={"idempotency_key": key},
            )
        except stripe.CardError as error:
            return PaymentResult(
                status="declined",
                provider_payment_id=provider_payment_id,
                decline_code=(error.error.decline_code if error.error else None) or error.code,
            )
        except stripe.InvalidRequestError as error:
            if error.code == "payment_intent_unexpected_state":
                return await self._earlier_attempt(provider_payment_id)
            if _is_bad_token(error):
                raise InvalidPaymentToken(confirmation_token) from error
            raise
        except _UNAVAILABLE as error:
            raise PaymentProviderUnavailable(str(error)) from error
        return _result(intent)

    async def cancel(self, *, provider_payment_id: str) -> CancelOutcome:
        try:
            # No idempotency key of ours: canceling twice is harmless, and with a fixed key Stripe
            # would answer a retry with the first answer for a day, even if that was a 500.
            intent = await self._client.v1.payment_intents.cancel_async(provider_payment_id)
        except stripe.InvalidRequestError as error:
            if error.code != "payment_intent_unexpected_state":
                raise
            # Already succeeded (or already canceled): ask what it is.
            try:
                intent = await self._client.v1.payment_intents.retrieve_async(provider_payment_id)
            except _UNAVAILABLE as unavailable:
                raise PaymentProviderUnavailable(str(unavailable)) from unavailable
        except _UNAVAILABLE as error:
            raise PaymentProviderUnavailable(str(error)) from error
        match intent.status:
            case "canceled" | "succeeded" as outcome:
                return outcome
            case other:
                raise RuntimeError(f"PaymentIntent {intent.id} is {other} after cancel")

    async def capture(self, *, provider_payment_id: str) -> CaptureOutcome:
        try:
            # No idempotency key of ours, like cancel: capturing twice is refused, not repeated.
            intent = await self._client.v1.payment_intents.capture_async(provider_payment_id)
        except stripe.InvalidRequestError as error:
            if error.code != "payment_intent_unexpected_state":
                raise
            # Already captured (an earlier answer was lost), or canceled (the hold ran out).
            try:
                intent = await self._client.v1.payment_intents.retrieve_async(provider_payment_id)
            except _UNAVAILABLE as unavailable:
                raise PaymentProviderUnavailable(str(unavailable)) from unavailable
        except _UNAVAILABLE as error:
            raise PaymentProviderUnavailable(str(error)) from error
        match intent.status:
            case "succeeded" | "canceled" as outcome:
                return outcome
            case other:
                raise RuntimeError(f"PaymentIntent {intent.id} is {other} after capture")

    async def _earlier_attempt(self, provider_payment_id: str) -> PaymentResult:
        """The intent can't be confirmed again: an earlier attempt already succeeded, or is
        waiting for 3D Secure, or holds the money. Report that attempt; this token was not
        charged."""
        try:
            intent = await self._client.v1.payment_intents.retrieve_async(provider_payment_id)
        except _UNAVAILABLE as error:
            raise PaymentProviderUnavailable(str(error)) from error
        result = _result(intent)
        return PaymentResult(
            status=result.status,
            provider_payment_id=result.provider_payment_id,
            client_secret=result.client_secret,
            decline_code=result.decline_code,
            earlier_attempt=True,
        )


def _result(intent: stripe.PaymentIntent) -> PaymentResult:
    match intent.status:
        case "succeeded":
            return PaymentResult(status="succeeded", provider_payment_id=intent.id)
        case "requires_capture":  # manual capture: held, not taken
            return PaymentResult(status="authorized", provider_payment_id=intent.id)
        case "requires_action":
            return PaymentResult(
                status="requires_action",
                provider_payment_id=intent.id,
                client_secret=intent.client_secret,
            )
        case "requires_payment_method":  # declined without raising (rare)
            last_error = intent.last_payment_error
            return PaymentResult(
                status="declined",
                provider_payment_id=intent.id,
                decline_code=(last_error.decline_code or last_error.code) if last_error else None,
            )
        case other:
            # processing...: not possible for cards.
            raise RuntimeError(f"PaymentIntent {intent.id} has unexpected status {other}")
