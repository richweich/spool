"""`StripeProvider`: the PaymentProvider for Stripe's sandbox (stripe-python 17, async).

One API call per step. `card_preview` retrieves the ConfirmationToken the browser made, and
`confirm` creates and confirms a PaymentIntent with it in a single request. Cards only
(`allowed_payment_method_types`), which never redirect: 3D Secure runs in a Stripe.js modal driven
by the client secret, so no `return_url` is needed.

Stripe errors are translated into the provider's three outcomes and two exceptions, so nothing
outside this file knows Stripe's error classes.
"""

import uuid
from typing import Literal

import stripe
from stripe.params import PaymentIntentCreateParams

from store_api.payments import (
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

    async def confirm(
        self,
        *,
        confirmation_token: str,
        amount_cents: int,
        currency: str,
        order_id: uuid.UUID,
        idempotency_key: str,
    ) -> PaymentResult:
        params: PaymentIntentCreateParams = {
            "amount": amount_cents,
            "currency": currency.lower(),
            "confirm": True,
            "confirmation_token": confirmation_token,
            # Cards only, like the web's Payment Element (no Link). Cards never redirect: 3D
            # Secure runs in Stripe.js's modal. (Stripe takes this or automatic_payment_methods.)
            "allowed_payment_method_types": ["card"],
            # The webhook (next) finds the order from the PaymentIntent.
            "metadata": {"order_id": str(order_id)},
        }
        try:
            intent = await self._client.v1.payment_intents.create_async(
                params, options={"idempotency_key": idempotency_key}
            )
        except stripe.CardError as error:
            declined = error.error.payment_intent if error.error is not None else None
            if declined is None:
                raise  # a card error without its PaymentIntent: nothing to record, so a 500
            return PaymentResult(
                status="declined",
                provider_payment_id=declined.id,
                decline_code=(error.error.decline_code if error.error else None) or error.code,
            )
        except stripe.InvalidRequestError as error:
            if _is_bad_token(error):
                raise InvalidPaymentToken(confirmation_token) from error
            raise
        except _UNAVAILABLE as error:
            raise PaymentProviderUnavailable(str(error)) from error

        match intent.status:
            case "succeeded":
                return PaymentResult(status="succeeded", provider_payment_id=intent.id)
            case "requires_action":
                return PaymentResult(
                    status="requires_action",
                    provider_payment_id=intent.id,
                    client_secret=intent.client_secret,
                )
            case "requires_payment_method":  # declined without raising (rare on create)
                last_error = intent.last_payment_error
                return PaymentResult(
                    status="declined",
                    provider_payment_id=intent.id,
                    decline_code=(last_error.decline_code or last_error.code)
                    if last_error
                    else None,
                )
            case other:
                # processing, requires_capture...: not possible for cards with automatic capture.
                raise RuntimeError(f"PaymentIntent {intent.id} has unexpected status {other}")
