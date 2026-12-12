"""Payment providers: the only code that talks to Stripe, or pretends to (`FakeProvider`).

Card numbers never reach the store. The browser turns the card into a ConfirmationToken with
Stripe.js, and the API passes that token on. Paying is two calls, so the risk check (S6) fits
between them: read what the token says about the card, decide, then confirm the payment.
"""

import uuid
from dataclasses import dataclass
from typing import Literal, Protocol

PaymentStatus = Literal["succeeded", "requires_action", "declined"]


@dataclass(frozen=True)
class CardPreview:
    """What the provider tells us about the card: no number, no name."""

    brand: str
    country: str | None
    funding: str | None  # credit, debit, prepaid
    fingerprint: str | None  # the provider's ID for the card number; hash it before storing


@dataclass(frozen=True)
class PaymentResult:
    status: PaymentStatus
    provider_payment_id: str
    # Only for requires_action: the browser passes it to Stripe.js to run 3D Secure.
    client_secret: str | None = None
    # Only for declined: the provider's reason, e.g. insufficient_funds.
    decline_code: str | None = None


class InvalidPaymentToken(Exception):
    """The token is unknown, expired, or already used: the customer enters the card again."""


class PaymentProviderUnavailable(Exception):
    """The provider didn't answer. The payment may or may not exist on its side, so the order
    stays as it was, and a retry must reuse the same idempotency key to find it again."""


class PaymentProvider(Protocol):
    @property
    def name(self) -> Literal["stripe", "fake"]:  # payments.provider
        ...

    async def card_preview(self, confirmation_token: str) -> CardPreview: ...

    async def confirm(
        self,
        *,
        confirmation_token: str,
        amount_cents: int,
        currency: str,
        order_id: uuid.UUID,
        idempotency_key: str,
    ) -> PaymentResult:
        """Create and confirm the payment in one call (automatic capture). The provider must
        treat a repeated `idempotency_key` as the same payment, never as a second charge."""
        ...


@dataclass(frozen=True)
class _FakeCard:
    preview: CardPreview
    status: PaymentStatus
    decline_code: str | None = None
    unavailable: bool = False  # the provider doesn't answer the confirm call


# Named after Stripe's test cards, so tests read like the real thing.
FAKE_TOKENS = {
    "fake_visa": _FakeCard(CardPreview("visa", "US", "credit", "fp_visa"), "succeeded"),
    "fake_3ds": _FakeCard(CardPreview("visa", "GB", "credit", "fp_3ds"), "requires_action"),
    "fake_declined": _FakeCard(
        CardPreview("mastercard", "US", "debit", "fp_declined"), "declined", "generic_decline"
    ),
    "fake_insufficient_funds": _FakeCard(
        CardPreview("visa", "PH", "debit", "fp_no_funds"), "declined", "insufficient_funds"
    ),
    "fake_unavailable": _FakeCard(
        CardPreview("visa", "US", "credit", "fp_down"), "succeeded", unavailable=True
    ),
}


class FakeProvider:
    """In-process provider: tests and local dev now, backfill at simulator speed later (S7).
    The token picks the outcome (`FAKE_TOKENS`). Like Stripe, it remembers idempotency keys."""

    name: Literal["fake"] = "fake"

    def __init__(self) -> None:
        self._by_idempotency_key: dict[str, PaymentResult] = {}
        self.confirm_calls = 0  # for tests: how many times the "card network" was reached

    def _card(self, token: str) -> _FakeCard:
        card = FAKE_TOKENS.get(token)
        if card is None:
            raise InvalidPaymentToken(token)
        return card

    async def card_preview(self, confirmation_token: str) -> CardPreview:
        return self._card(confirmation_token).preview

    async def confirm(
        self,
        *,
        confirmation_token: str,
        amount_cents: int,
        currency: str,
        order_id: uuid.UUID,
        idempotency_key: str,
    ) -> PaymentResult:
        if idempotency_key in self._by_idempotency_key:
            return self._by_idempotency_key[idempotency_key]
        card = self._card(confirmation_token)
        if card.unavailable:
            raise PaymentProviderUnavailable("fake provider is down")
        self.confirm_calls += 1
        payment_id = f"fake_pi_{uuid.uuid4().hex}"
        result = PaymentResult(
            status=card.status,
            provider_payment_id=payment_id,
            client_secret=f"{payment_id}_secret" if card.status == "requires_action" else None,
            decline_code=card.decline_code,
        )
        self._by_idempotency_key[idempotency_key] = result
        return result
