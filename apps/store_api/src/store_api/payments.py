"""Payment providers: the only code that talks to Stripe, or pretends to (`FakeProvider`).

Card numbers never reach the store. The browser turns the card into a ConfirmationToken with
Stripe.js, and the API passes that token on. Paying is three calls (ADR-0015):

1. `card_preview`: what the token says about the card. The risk check (S6) goes after it.
2. `create_payment`: the order's one payment on the provider's side, not yet charged. The store
   saves its ID before any card is charged, so a webhook can always find it.
3. `confirm`: charge a card on that payment. A retry, with the same card or another, confirms the
   same payment: if an earlier attempt already went through, the provider says so instead of
   charging again.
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
    # The payment was already past this point from an earlier attempt (say, a confirm whose
    # answer was lost): this token was not charged, and the card on the payment is the earlier one.
    earlier_attempt: bool = False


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

    async def create_payment(
        self, *, amount_cents: int, currency: str, order_id: uuid.UUID, idempotency_key: str
    ) -> str:
        """The order's one payment, not yet charged; returns its provider ID. The same
        `idempotency_key` always returns the same payment."""
        ...

    async def confirm(self, *, provider_payment_id: str, confirmation_token: str) -> PaymentResult:
        """Charge the card on this payment (automatic capture). Retrying with the same token
        repeats the same request; a payment that already succeeded (or waits for 3D Secure) is
        reported with `earlier_attempt=True` and never charged again."""
        ...


@dataclass(frozen=True)
class _FakeCard:
    preview: CardPreview
    status: PaymentStatus
    decline_code: str | None = None
    unavailable: bool = False  # the provider doesn't answer the confirm call
    answer_lost: bool = False  # the provider acts on the card, but the answer never arrives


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
    "fake_lost_answer": _FakeCard(
        CardPreview("visa", "US", "credit", "fp_lost"), "succeeded", answer_lost=True
    ),
    "fake_3ds_lost_answer": _FakeCard(
        CardPreview("visa", "GB", "credit", "fp_3ds_lost"), "requires_action", answer_lost=True
    ),
}


@dataclass
class _FakePayment:
    id: str
    status: Literal["requires_payment_method", "succeeded", "requires_action"]


class FakeProvider:
    """In-process provider: tests and local dev now, backfill at simulator speed later (S7).
    The token picks the outcome (`FAKE_TOKENS`). Like Stripe (checked against the sandbox), it
    keeps one payment per idempotency key, repeats the answer for a repeated confirm, never
    charges a payment that succeeded, and lets a new card replace an unfinished 3D Secure."""

    name: Literal["fake"] = "fake"

    def __init__(self) -> None:
        self._by_key: dict[str, _FakePayment] = {}
        self._by_id: dict[str, _FakePayment] = {}
        self._confirmed: dict[tuple[str, str], PaymentResult] = {}
        self.confirm_calls = 0  # for tests: how many times the "card network" was reached

    def _card(self, token: str) -> _FakeCard:
        card = FAKE_TOKENS.get(token)
        if card is None:
            raise InvalidPaymentToken(token)
        return card

    async def card_preview(self, confirmation_token: str) -> CardPreview:
        return self._card(confirmation_token).preview

    async def create_payment(
        self, *, amount_cents: int, currency: str, order_id: uuid.UUID, idempotency_key: str
    ) -> str:
        payment = self._by_key.get(idempotency_key)
        if payment is None:
            payment = _FakePayment(f"fake_pi_{uuid.uuid4().hex}", "requires_payment_method")
            self._by_key[idempotency_key] = self._by_id[payment.id] = payment
        return payment.id

    async def confirm(self, *, provider_payment_id: str, confirmation_token: str) -> PaymentResult:
        card = self._card(confirmation_token)
        payment = self._by_id[provider_payment_id]
        repeated = self._confirmed.get((payment.id, confirmation_token))
        if repeated is not None:
            return repeated
        if payment.status == "succeeded":
            return self._result(payment, "succeeded", earlier_attempt=True)
        if card.unavailable:
            raise PaymentProviderUnavailable("fake provider is down")
        self.confirm_calls += 1
        if card.status != "declined":
            payment.status = card.status
        result = self._result(payment, card.status, decline_code=card.decline_code)
        self._confirmed[(payment.id, confirmation_token)] = result
        if card.answer_lost:
            raise PaymentProviderUnavailable("fake provider acted, then timed out")
        return result

    @staticmethod
    def _result(
        payment: _FakePayment,
        status: PaymentStatus,
        *,
        decline_code: str | None = None,
        earlier_attempt: bool = False,
    ) -> PaymentResult:
        return PaymentResult(
            status=status,
            provider_payment_id=payment.id,
            client_secret=f"{payment.id}_secret" if status == "requires_action" else None,
            decline_code=decline_code,
            earlier_attempt=earlier_attempt,
        )
