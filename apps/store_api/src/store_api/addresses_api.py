"""Saved shipping addresses (login required) and the countries Spool ships to (public).

Addresses are personal data: they never go into logs, and what leaves the store for fraud
features is only `normalized_hash` (see Address in models.py).
"""

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common.schemas import AddressAdded, AddressAddedEvent
from store_api import outbox
from store_api.auth import CurrentUser
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.errors import ApiError, ErrorResponse
from store_api.hashing import keyed_hash
from store_api.models import Address
from store_api.outbox import new_event_id
from store_api.settings import Settings
from store_api.shipping import COUNTRIES, CountryCode, shipping_cents

# A generous bound for real customers that keeps one account from becoming an address farm.
MAX_ADDRESSES = 20

router = APIRouter(prefix="/api", tags=["addresses"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]


class CountryOut(BaseModel):
    code: CountryCode
    name: str
    in_sentence: str  # "the Philippines": the name as it reads after "in"
    shipping_cents: int  # one standard shipment there


class AddressIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    line1: str = Field(min_length=1, max_length=200)
    line2: str | None = Field(default=None, max_length=200)
    city: str = Field(min_length=1, max_length=100)
    region: str | None = Field(default=None, max_length=100)
    postal_code: str = Field(min_length=1, max_length=20)
    country: CountryCode

    @field_validator("line2", "region")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        return value or None


class AddressOut(BaseModel):
    id: uuid.UUID
    name: str
    line1: str
    line2: str | None
    city: str
    region: str | None
    postal_code: str
    country: CountryCode


_NOT_WORD = re.compile(r"[\W_]+")


def normalized_address(address: AddressIn) -> str:
    """The place, spelled one way: case, punctuation and spacing don't matter, so "12 Rose St.,
    Apt 4B" and "12 rose st apt 4b" are the same address. The recipient's name is left out."""
    parts = [
        address.line1,
        address.line2,
        address.city,
        address.region,
        address.postal_code,
        address.country,
    ]
    return "|".join(_NOT_WORD.sub(" ", part or "").casefold().strip() for part in parts)


@router.get("/countries")
async def countries() -> list[CountryOut]:
    return [
        CountryOut(
            code=c.code,
            name=c.name,
            in_sentence=c.in_sentence,
            shipping_cents=shipping_cents(c.code),
        )
        for c in COUNTRIES
    ]


@router.get("/addresses", responses={401: {"model": ErrorResponse}})
async def list_addresses(user: CurrentUser, db: Db) -> list[AddressOut]:
    """The user's saved addresses, newest first."""
    rows = await db.scalars(
        select(Address)
        .where(Address.user_id == user.id)
        .order_by(Address.created_at.desc(), Address.id)
    )
    return [AddressOut.model_validate(row, from_attributes=True) for row in rows]


@router.post(
    "/addresses",
    status_code=status.HTTP_201_CREATED,
    responses={401: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def add_address(
    body: AddressIn, request: Request, user: CurrentUser, db: Db, clock: ClockDep
) -> AddressOut:
    """Save an address. Saving one the user already has (same place and recipient, however it is
    spelled) answers with the existing one, so a double submit doesn't make two."""
    settings: Settings = request.app.state.settings
    normalized_hash = keyed_hash(
        settings.identifier_hmac_key.get_secret_value(), normalized_address(body)
    )
    existing = await db.scalar(
        select(Address).where(
            Address.user_id == user.id,
            Address.normalized_hash == normalized_hash,
            func.lower(Address.name) == body.name.lower(),
        )
    )
    if existing is not None:
        return AddressOut.model_validate(existing, from_attributes=True)
    count = await db.scalar(select(func.count()).where(Address.user_id == user.id))
    if (count or 0) >= MAX_ADDRESSES:
        message = f"You can save up to {MAX_ADDRESSES} addresses. Remove one first."
        raise ApiError(409, "address_limit", message)
    address = Address(
        user_id=user.id,
        normalized_hash=normalized_hash,
        created_at=clock.now(),
        **body.model_dump(),
    )
    db.add(address)
    await db.flush()  # the address's ID, for the event
    hashes = outbox.hashes(db)
    payload = AddressAdded(
        user_id_hash=hashes.of(user.id),
        address_id=address.id,
        address_hash=normalized_hash,
        country=address.country,
        actor=hashes.actor(request, settings),
    )
    event = AddressAddedEvent(
        event_id=new_event_id(), event_time=address.created_at, payload=payload
    )
    outbox.record(db, event)
    await db.commit()
    return AddressOut.model_validate(address, from_attributes=True)


@router.delete(
    "/addresses/{address_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={401: {"model": ErrorResponse}},
)
async def remove_address(address_id: uuid.UUID, user: CurrentUser, db: Db) -> None:
    """Delete one of the user's addresses. Idempotent; someone else's address is left alone and
    looks the same as one that doesn't exist."""
    await db.execute(delete(Address).where(Address.id == address_id, Address.user_id == user.id))
    await db.commit()
