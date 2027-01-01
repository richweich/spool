"""The transactional outbox against real Postgres: events are written with their change, and
only hashes leave the store."""

import asyncio
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_store_api_addresses import ROSE_ST
from test_store_api_auth import PASSWORD, csrf_headers

from payguard.common.schemas import (
    STORE_EVENTS_TOPIC,
    AddressAddedEvent,
    UserLoggedIn,
    UserSignedUp,
    parse_store_event,
)
from store_api import outbox
from store_api.app import create_app
from store_api.devices import DEVICE_COOKIE
from store_api.hashing import keyed_hash, sha256_hex
from store_api.settings import Settings

pytestmark = pytest.mark.integration

SIM_NOW = datetime(2025, 2, 14, 9, 30, tzinfo=UTC)  # far from the wall clock on purpose
CLIENT_IP = "203.0.113.7"  # TEST-NET-3
EMAIL = "alex@example.com"


class FixedClock:
    def now(self) -> datetime:
        return SIM_NOW


@pytest.fixture
def client(clean_state: Settings) -> Iterator[TestClient]:
    with TestClient(
        create_app(clean_state, clock=FixedClock()), headers={"X-Forwarded-For": CLIENT_IP}
    ) as client:
        yield client


def hashed(settings: Settings, value: object) -> str:
    return keyed_hash(settings.identifier_hmac_key.get_secret_value(), str(value))


def outbox_rows(sql: Sql) -> list[tuple[str, str, dict[str, object], object]]:
    return [
        (topic, key, value, published_at)
        for topic, key, value, published_at in sql(
            "SELECT topic, key, value, published_at FROM outbox_events ORDER BY id"
        )
    ]


def post_auth(client: TestClient, action: str, email: str = EMAIL) -> int:
    response = client.post(f"/api/auth/{action}", json={"email": email, "password": PASSWORD})
    return response.status_code


def test_signup_writes_its_event_with_the_user(
    client: TestClient, sql: Sql, clean_state: Settings
) -> None:
    assert post_auth(client, "signup") == 201
    [(user_id,)] = sql("SELECT id FROM users")
    [(topic, key, value, published_at)] = outbox_rows(sql)

    event = parse_store_event(json.dumps(value))
    assert isinstance(event, UserSignedUp)
    assert (topic, published_at) == (STORE_EVENTS_TOPIC, None)
    assert event.event_time == SIM_NOW  # the store's Clock, not the wall clock
    assert event.payload.user_id_hash == hashed(clean_state, user_id)
    assert key == event.payload.user_id_hash  # one user's events stay on one partition
    [(email_hmac,)] = sql("SELECT email_hmac FROM login_events")
    assert event.payload.email_hash == email_hmac  # joins with the store's own hashes
    device_id = sha256_hex(client.cookies[DEVICE_COOKIE])
    assert event.payload.actor.device_id_hash == hashed(clean_state, device_id)
    assert event.payload.actor.ip_hash == hashed(clean_state, CLIENT_IP)


def test_failed_attempts_are_published_too_keyed_by_device(client: TestClient, sql: Sql) -> None:
    assert post_auth(client, "login", "nobody@example.com") == 401
    assert post_auth(client, "signup") == 201
    assert post_auth(client, "signup") == 409  # email_taken: same browser, same email

    events = [parse_store_event(json.dumps(value)) for _, _, value, _ in outbox_rows(sql)]
    assert [(e.event_type, e.payload.failure_reason) for e in events] == [  # type: ignore[union-attr]
        ("user.logged_in", "unknown_email"),
        ("user.signed_up", None),
        ("user.signed_up", "email_taken"),
    ]
    unknown = events[0]
    assert isinstance(unknown, UserLoggedIn)
    assert unknown.payload.user_id_hash is None
    [key, _, _] = [key for _, key, _, _ in outbox_rows(sql)]
    assert key == unknown.payload.actor.device_id_hash


def test_no_raw_identifier_leaves_the_store(client: TestClient, sql: Sql) -> None:
    post_auth(client, "signup")
    post_auth(client, "login", "nobody@example.com")
    client.post("/api/addresses", json=ROSE_ST, headers=csrf_headers(client))
    [(user_id,)] = sql("SELECT id FROM users")
    written = json.dumps([value for _, _, value, _ in outbox_rows(sql)]).lower()
    raw = [EMAIL, "nobody@example.com", CLIENT_IP, str(user_id), client.cookies[DEVICE_COOKIE]]
    raw += [sha256_hex(client.cookies[DEVICE_COOKIE])]  # the devices table's ID, unkeyed
    raw += [ROSE_ST["name"].lower(), ROSE_ST["line1"].lower(), ROSE_ST["city"].lower()]
    assert [value for value in raw if value in written] == []


def test_a_new_address_is_published_once(
    client: TestClient, sql: Sql, clean_state: Settings
) -> None:
    post_auth(client, "signup")
    first = client.post("/api/addresses", json=ROSE_ST, headers=csrf_headers(client))
    again = client.post("/api/addresses", json=ROSE_ST, headers=csrf_headers(client))
    assert (first.status_code, again.json()["id"]) == (201, first.json()["id"])

    [(user_id, normalized_hash)] = sql("SELECT user_id, normalized_hash FROM addresses")
    [_, (_, key, value, _)] = outbox_rows(sql)  # the signup, then one address
    event = parse_store_event(json.dumps(value))
    assert isinstance(event, AddressAddedEvent)
    assert str(event.payload.address_id) == first.json()["id"]
    assert event.payload.address_hash == normalized_hash
    assert (event.payload.country, event.event_time) == ("PH", SIM_NOW)
    assert key == event.payload.user_id_hash == hashed(clean_state, user_id)


def test_an_event_rolls_back_with_its_change(clean_state: Settings, sql: Sql) -> None:
    """The point of the outbox: no event for a change that didn't commit."""
    event = UserSignedUp.model_validate(
        {
            "event_id": uuid.uuid4(),
            "event_time": SIM_NOW,
            "payload": {
                "user_id_hash": "a" * 64,
                "email_hash": "b" * 64,
                "success": True,
                "failure_reason": None,
                "actor": {"device_id_hash": "c" * 64, "ip_hash": None},
            },
        }
    )

    async def write_then_roll_back() -> None:
        engine = create_async_engine(clean_state.database_url())
        try:
            async with async_sessionmaker(engine)() as db:
                outbox.record(db, event)
                await db.flush()  # the row reached Postgres...
                await db.rollback()  # ...and goes with the transaction
        finally:
            await engine.dispose()

    asyncio.run(write_then_roll_back())
    assert sql("SELECT count(*) FROM outbox_events") == [(0,)]
