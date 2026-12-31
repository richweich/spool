"""Checking a gift card's balance: `POST /api/gift-cards/balance`, open to visitors, since the
person who got the card may have no account.

It is what thieves use too: to guess codes, and to find out which stolen ones still have money.
So every check counts against a limit per device and IP, right code or not, and is recorded
(redemption.find_card). POST, so a code never ends up in a URL, a log or a browser history.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.auth import OptionalUser
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.devices import device_id
from store_api.errors import ErrorResponse
from store_api.gift_card_ledger import balance_cents, held_cents
from store_api.net import client_ip
from store_api.ratelimit import Limit, RateLimiter
from store_api.redemption import CODE_MAX, find_card
from store_api.settings import Settings

router = APIRouter(prefix="/api/gift-cards", tags=["gift cards"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]


class BalanceRequest(BaseModel):
    code: str = Field(min_length=1, max_length=CODE_MAX)


class GiftCardBalance(BaseModel):
    code_last4: str
    balance_cents: int  # what it can pay for now
    held_cents: int  # reserved by an order that isn't paid yet: comes back if that one fails


@router.post("/balance", responses={400: {"model": ErrorResponse}, 429: {"model": ErrorResponse}})
async def balance(
    body: BalanceRequest, request: Request, db: Db, clock: ClockDep, user: OptionalUser
) -> GiftCardBalance:
    """What a gift card is worth now. A wrong code gets the same answer as at checkout."""
    settings: Settings = request.app.state.settings
    ratelimiter: RateLimiter = request.app.state.ratelimiter
    window = settings.gift_card_checks_window_seconds
    await ratelimiter.hit(
        Limit("gift_card_checks_device", settings.gift_card_checks_per_device, window, "local"),
        device_id(request),
    )
    await ratelimiter.hit(
        Limit("gift_card_checks_ip", settings.gift_card_checks_per_ip, window, "local"),
        client_ip(request, settings.trusted_proxy_hops),
    )
    card = await find_card(request, db, clock, user, body.code, "balance")
    return GiftCardBalance(
        code_last4=card.code_last4 or "",
        balance_cents=await balance_cents(db, card.id),
        # Not on a voided card: there it never comes back.
        held_cents=0 if card.voided_at else await held_cents(db, card.id),
    )
