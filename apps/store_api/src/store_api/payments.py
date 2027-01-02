"""Payment providers: the only code that talks to Stripe, or pretends to (`FakeProvider`).

Card numbers never reach the store. The browser turns the card into a ConfirmationToken with
Stripe.js, and the API passes that token on. Paying is three calls (ADR-0015):

1. `card_preview`: what the token says about the card. The risk check (S6) goes after it.
2. `create_payment`: the order's one payment on the provider's side, not yet charged. The store
   saves its ID before any card is charged, so a webhook can always find it.
3. `confirm`: charge a card on that payment. A retry, with the same card or another, confirms the
   same payment: if an earlier attempt already went through, the provider says so instead of
   charging again.

And `cancel` (ADR-0017): before an order that may have been charged is replaced, or ended because
nobody came back to pay it, its payment is
canceled on the provider's side. Once canceled it can never be charged; if it already was, the
provider says so and the order is paid instead.
"""

import re
import uuid
from dataclasses import dataclass, replace
from typing import Annotated, Literal, Protocol

from fastapi import Depends, Request

# Stripe refuses to charge less than this (docs.stripe.com/currencies, for USD).
MIN_CHARGE_CENTS = 50

# `authorized`: the money is held on the card, not taken (manual capture, for review in S6).
PaymentStatus = Literal["succeeded", "authorized", "requires_action", "declined"]
# Automatic: the card is charged when confirmed. Manual: only held, until `capture` (or
# `cancel`, which releases the hold). A hold lasts 7 days for an online card payment; uncaptured
# after that, the provider releases it and the payment is canceled.
Capture = Literal["automatic", "manual"]
# What a payment ended as after `cancel`: canceled for good, or already charged.
CancelOutcome = Literal["canceled", "succeeded"]
# What a held payment ended as after `capture`: charged, or canceled (its hold ran out, or it
# was canceled before).
CaptureOutcome = Literal["succeeded", "canceled"]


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

    async def confirm(
        self, *, provider_payment_id: str, confirmation_token: str, capture: Capture = "automatic"
    ) -> PaymentResult:
        """Charge the card on this payment, or with manual capture only hold the amount
        (`authorized`). Retrying with the same token and capture repeats the same request; a
        payment already past this point (succeeded, held, or waiting for 3D Secure) is reported
        with `earlier_attempt=True` and never charged again."""
        ...

    async def capture(self, *, provider_payment_id: str) -> CaptureOutcome:
        """Take the money a held payment holds: "succeeded", also if it already was. "canceled"
        if the hold ran out or the payment was canceled: nothing can be taken any more."""
        ...

    async def cancel(self, *, provider_payment_id: str) -> CancelOutcome:
        """Make sure this payment is never charged: "canceled" from then on, whatever arrives
        later. "succeeded" if it already was (say, a confirm whose answer was lost). Canceling
        twice answers the same."""
        ...


def get_payment_provider(request: Request) -> PaymentProvider:
    provider: PaymentProvider = request.app.state.payment_provider
    return provider


Provider = Annotated[PaymentProvider, Depends(get_payment_provider)]


@dataclass(frozen=True)
class _FakeCard:
    preview: CardPreview
    status: PaymentStatus
    decline_code: str | None = None
    unavailable: bool = False  # the provider doesn't answer the confirm call
    answer_lost: bool = False  # the provider acts on the card, but the answer never arrives


_FAKE_SUFFIX = re.compile(r"[A-Za-z0-9-]{1,36}")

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
    status: Literal[
        "requires_payment_method", "succeeded", "requires_capture", "requires_action", "canceled"
    ]
    capture: Capture = "automatic"


class FakeProvider:
    """In-process provider: tests and local dev now, backfill at simulator speed later (S7).
    The token picks the outcome (`FAKE_TOKENS`). Like Stripe (checked against the sandbox), it
    keeps one payment per idempotency key, repeats the answer for a repeated confirm, never
    charges a payment that succeeded, lets a new card replace an unfinished 3D Secure, and
    cancels anything that hasn't succeeded."""

    name: Literal["fake"] = "fake"

    def __init__(self) -> None:
        self._by_key: dict[str, _FakePayment] = {}
        self._by_id: dict[str, _FakePayment] = {}
        self._confirmed: dict[tuple[str, str, Capture], PaymentResult] = {}
        self.capture_calls = 0  # for tests: how many times money was taken from a hold
        self.confirm_calls = 0  # for tests: how many times the "card network" was reached
        self.down = False  # for tests: every call fails as if the provider didn't answer

    def _card(self, token: str) -> _FakeCard:
        """`fake_visa` is one card everyone shares; `fake_visa.<suffix>` is a card of its own that
        behaves the same, with the suffix in its fingerprint. Distinct customers need distinct
        cards, or PayGuard rightly sees one card on many accounts (S6)."""
        base, dot, suffix = token.partition(".")
        card = FAKE_TOKENS.get(base)
        if card is None or (dot and not _FAKE_SUFFIX.fullmatch(suffix)):
            raise InvalidPaymentToken(token)
        if not dot:
            return card
        preview = replace(card.preview, fingerprint=f"{card.preview.fingerprint}_{suffix}")
        return replace(card, preview=preview)

    def _check_up(self) -> None:
        if self.down:
            raise PaymentProviderUnavailable("fake provider is down")

    async def card_preview(self, confirmation_token: str) -> CardPreview:
        self._check_up()
        return self._card(confirmation_token).preview

    async def create_payment(
        self, *, amount_cents: int, currency: str, order_id: uuid.UUID, idempotency_key: str
    ) -> str:
        self._check_up()
        if amount_cents < MIN_CHARGE_CENTS:  # like Stripe's amount_too_small: our bug
            raise RuntimeError(f"can't charge {amount_cents} cents")
        payment = self._by_key.get(idempotency_key)
        if payment is None:
            payment = _FakePayment(f"fake_pi_{uuid.uuid4().hex}", "requires_payment_method")
            self._by_key[idempotency_key] = self._by_id[payment.id] = payment
        return payment.id

    async def confirm(
        self, *, provider_payment_id: str, confirmation_token: str, capture: Capture = "automatic"
    ) -> PaymentResult:
        self._check_up()
        card = self._card(confirmation_token)
        payment = self._by_id[provider_payment_id]
        if payment.status == "canceled":  # Stripe refuses any operation on a canceled payment
            raise RuntimeError(f"payment {payment.id} was canceled")
        repeated = self._confirmed.get((payment.id, confirmation_token, capture))
        if repeated is not None:
            return repeated
        if payment.status == "succeeded":
            return self._result(payment, "succeeded", earlier_attempt=True)
        if payment.status == "requires_capture":
            return self._result(payment, "authorized", earlier_attempt=True)
        if payment.status == "requires_action":
            # Like Stripe with capture_method on the confirm: the waiting attempt is reported,
            # not replaced. The customer finishes that card's 3D Secure; nothing is charged twice.
            return self._result(payment, "requires_action", earlier_attempt=True)
        if card.unavailable:
            raise PaymentProviderUnavailable("fake provider is down")
        self.confirm_calls += 1
        payment.capture = capture
        status: PaymentStatus = card.status
        if status == "succeeded" and capture == "manual":
            status = "authorized"
        if status != "declined":
            payment.status = "requires_capture" if status == "authorized" else status
        result = self._result(payment, status, decline_code=card.decline_code)
        self._confirmed[(payment.id, confirmation_token, capture)] = result
        if card.answer_lost:
            raise PaymentProviderUnavailable("fake provider acted, then timed out")
        return result

    async def cancel(self, *, provider_payment_id: str) -> CancelOutcome:
        self._check_up()
        payment = self._by_id.get(provider_payment_id)
        if payment is None:
            # Made by another process (the worker cancels what the API created) or before a
            # restart: this one can't know how it went, and fake money never moved.
            return "canceled"
        if payment.status != "succeeded":
            payment.status = "canceled"  # a hold is released
        return "succeeded" if payment.status == "succeeded" else "canceled"

    async def capture(self, *, provider_payment_id: str) -> CaptureOutcome:
        self._check_up()
        payment = self._by_id.get(provider_payment_id)
        if payment is None:
            return "succeeded"  # made by another process or before a restart, like cancel
        if payment.status == "requires_capture":
            self.capture_calls += 1
            payment.status = "succeeded"
        if payment.status in ("succeeded", "canceled"):
            return "succeeded" if payment.status == "succeeded" else "canceled"
        raise RuntimeError(f"payment {payment.id} can't be captured: {payment.status}")

    def finish_3d_secure(self, provider_payment_id: str) -> None:
        """The customer passes their bank's check (the browser's part, in tests and the
        simulator): the payment succeeds, or is held with manual capture, and only the webhook
        would tell the store."""
        payment = self._by_id[provider_payment_id]
        if payment.status != "requires_action":
            raise RuntimeError(f"payment {payment.id} isn't waiting for 3D Secure")
        payment.status = "requires_capture" if payment.capture == "manual" else "succeeded"

    def expire_hold(self, provider_payment_id: str) -> None:
        """Seven days pass without a capture: the card network releases the money."""
        payment = self._by_id[provider_payment_id]
        if payment.status != "requires_capture":
            raise RuntimeError(f"payment {payment.id} holds nothing")
        payment.status = "canceled"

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
