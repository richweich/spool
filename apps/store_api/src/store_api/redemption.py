"""Gift card codes that customers type: finding the card, and what it covers of an order. The
quote (which shows that) and checkout (which reserves it) share it, so they can't disagree
(ADR-0023).

The quote holds nothing. Checkout creates the order and reserves the money in one transaction,
and `orders.settle` spends it or gives it back.

A code is money for whoever has it, so an endpoint that says whether one is valid is a place to
guess them. Codes are long enough that guessing is hopeless (gift_cards.py), but a script that
tries must still be slowed down and leave a trace: wrong codes are limited per customer, device
and IP, also while Redis is down (ADR-0016), and recorded in gift_card_lookups.
"""

import uuid
from typing import Literal

from fastapi import Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common import schemas as events
from store_api import outbox
from store_api.clock import Clock
from store_api.devices import device_id, touch_device
from store_api.errors import ApiError
from store_api.gift_card_ledger import balance_cents, held_for_cart
from store_api.gift_cards import find_by_code
from store_api.models import GiftCard, GiftCardLookup, User
from store_api.net import client_ip, stored_client_ip
from store_api.payments import MIN_CHARGE_CENTS
from store_api.ratelimit import Limit, RateLimiter
from store_api.settings import Settings

CODE_MAX = 64  # a code is 25 characters; room for the spaces people type


class AppliedGiftCard(BaseModel):
    code_last4: str
    amount_cents: int  # what it pays of this order
    left_cents: int  # what it is still worth afterwards


async def find_card(
    request: Request,
    db: AsyncSession,
    clock: Clock,
    user: User | None,
    code: str,
    source: Literal["balance", "checkout"],
) -> GiftCard:
    """The card a customer typed the code of. Wrong codes get one answer, and are counted and
    recorded, which commits: call it before changing anything."""
    settings: Settings = request.app.state.settings
    ratelimiter: RateLimiter = request.app.state.ratelimiter
    window = settings.gift_card_failures_window_seconds
    limits = [
        (
            Limit(
                "gift_card_failures_device",
                settings.gift_card_failures_per_device,
                window,
                "local",
            ),
            device_id(request),
        ),
        (
            Limit("gift_card_failures_ip", settings.gift_card_failures_per_ip, window, "local"),
            client_ip(request, settings.trusted_proxy_hops),
        ),
    ]
    if user is not None:
        per_user = settings.gift_card_failures_per_user
        limits.append((Limit("gift_card_failures_user", per_user, window, "local"), str(user.id)))
    for limit, identifier in limits:
        await ratelimiter.check(limit, identifier)
    card = await find_by_code(db, code)
    if card is None or source == "balance":
        now = clock.now()
        db.add(
            GiftCardLookup(
                event_time=now,
                source=source,
                gift_card_id=card.id if card else None,
                user_id=user.id if user else None,
                device_id=await touch_device(db, request, clock),
                ip=stored_client_ip(request, settings.trusted_proxy_hops),
            )
        )
        hashes = outbox.hashes(db)
        payload = events.GiftCardBalanceChecked(
            source=source,
            gift_card_id=card.id if card else None,
            user_id_hash=hashes.maybe(user.id if user else None),
            actor=hashes.actor(request, settings),
        )
        event = events.GiftCardBalanceCheckedEvent(
            event_id=outbox.new_event_id(), event_time=now, payload=payload
        )
        outbox.record(db, event)
        await db.commit()
    if card is None:
        for limit, identifier in limits:
            await ratelimiter.hit(limit, identifier)
        raise ApiError(400, "gift_card_invalid", "That gift card code isn't valid.")
    return card


async def apply_card(
    db: AsyncSession, card: GiftCard, cart_id: uuid.UUID, *, total_cents: int, payable_cents: int
) -> AppliedGiftCard:
    """What the card pays of an order: at most `payable_cents` of its `total_cents`. Only a
    reading: nothing is held until `gift_card_ledger.reserve`, which checks again under the
    card's lock."""
    if payable_cents == 0:
        # Otherwise stolen money could hop from card to card until nobody can follow it.
        raise ApiError(400, "gift_card_not_usable", "A gift card can't pay for other gift cards.")
    # An unpaid order of this same cart may hold the money: a "Place order" whose payment got no
    # answer. Checkout replaces that order, so its hold is still this customer's to use.
    # On a voided card it isn't: once released, it is voided too.
    held = 0 if card.voided_at else await held_for_cart(db, card.id, cart_id)
    available = await balance_cents(db, card.id) + held
    if available <= 0:
        raise ApiError(400, "gift_card_empty", "There's no money left on this gift card.")
    amount = min(available, payable_cents)
    if 0 < total_cents - amount < MIN_CHARGE_CENTS:
        # Too little left to charge a card: pay a few cents less, which stay on the gift card.
        amount = total_cents - MIN_CHARGE_CENTS
    return AppliedGiftCard(
        code_last4=card.code_last4 or "", amount_cents=amount, left_cents=available - amount
    )
