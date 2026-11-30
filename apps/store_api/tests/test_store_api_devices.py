"""Device cookie, devices table and login_events against real Postgres."""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from conftest import Sql
from fastapi.testclient import TestClient

from store_api.app import create_app
from store_api.devices import DEVICE_COOKIE
from store_api.hashing import keyed_hash, sha256_hex
from store_api.settings import Settings

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery"
SIM_NOW = datetime(2025, 2, 14, 9, 30, tzinfo=UTC)  # far from the wall clock on purpose
CLIENT_IP = "203.0.113.7"  # TEST-NET-3


class FixedClock:
    def now(self) -> datetime:
        return SIM_NOW


@pytest.fixture
def client(clean_state: Settings) -> Iterator[TestClient]:
    # X-Forwarded-For as the trusted proxy (Next.js) would set it.
    with TestClient(
        create_app(clean_state, clock=FixedClock()), headers={"X-Forwarded-For": CLIENT_IP}
    ) as client:
        yield client


def post_auth(client: TestClient, action: str, email: str, password: str = PASSWORD) -> int:
    response = client.post(f"/api/auth/{action}", json={"email": email, "password": password})
    return response.status_code


def events(sql: Sql) -> list[tuple[object, ...]]:
    return sql(
        "SELECT kind, success, failure_reason, user_id IS NOT NULL, email_hmac, device_id,"
        " host(ip), event_time FROM login_events ORDER BY id"
    )


def test_first_api_request_sets_a_device_cookie_but_writes_no_row(
    client: TestClient, sql: Sql
) -> None:
    first = client.get("/api/version")
    assert DEVICE_COOKIE in first.cookies
    assert "HttpOnly" in first.headers["set-cookie"]
    assert sql("SELECT count(*) FROM devices") == [(0,)]  # browsing isn't a meaningful action

    second = client.get("/api/version")
    assert DEVICE_COOKIE not in second.cookies  # kept, not reissued


def test_probes_and_metrics_get_no_device_cookie(client: TestClient) -> None:
    for path in ("/healthz", "/readyz", "/metrics"):
        assert "set-cookie" not in client.get(path).headers, path


def test_invalid_device_cookie_is_replaced(client: TestClient) -> None:
    client.cookies.set(DEVICE_COOKIE, "not-a-token")
    response = client.get("/api/version")
    assert response.cookies[DEVICE_COOKIE] != "not-a-token"


def test_signup_records_the_device_hashed_and_ties_the_session_to_it(
    client: TestClient, sql: Sql
) -> None:
    assert post_auth(client, "signup", "alex@example.com") == 201
    token = client.cookies[DEVICE_COOKIE]
    [(device_id, first_seen, user_agent)] = sql("SELECT id, first_seen, user_agent FROM devices")
    assert device_id == sha256_hex(token)
    assert first_seen == SIM_NOW
    assert user_agent == "testclient"
    assert sql("SELECT device_id, host(ip) FROM sessions") == [(device_id, CLIENT_IP)]


def test_every_attempt_is_a_login_event_with_sim_time(
    client: TestClient, sql: Sql, clean_state: Settings
) -> None:
    assert post_auth(client, "signup", "alex@example.com") == 201
    assert post_auth(client, "signup", "Alex@Example.com") == 409
    assert post_auth(client, "login", "alex@example.com", "wrong password!") == 401
    assert post_auth(client, "login", "nobody@example.com") == 401
    assert post_auth(client, "login", "alex@example.com") == 200

    device_id = sha256_hex(client.cookies[DEVICE_COOKIE])
    alex = keyed_hash(clean_state.identifier_hmac_key.get_secret_value(), "alex@example.com")
    nobody = keyed_hash(clean_state.identifier_hmac_key.get_secret_value(), "nobody@example.com")
    assert [row[:5] for row in events(sql)] == [
        ("signup", True, None, True, alex),
        ("signup", False, "email_taken", False, alex),
        ("login", False, "wrong_password", True, alex),
        ("login", False, "unknown_email", False, nobody),
        ("login", True, None, True, alex),
    ]
    assert {(row[5], row[6], row[7]) for row in events(sql)} == {(device_id, CLIENT_IP, SIM_NOW)}


def test_email_hash_is_keyed_not_a_plain_hash(client: TestClient, sql: Sql) -> None:
    post_auth(client, "login", "nobody@example.com")
    [(stored,)] = sql("SELECT email_hmac FROM login_events")
    assert stored != sha256_hex("nobody@example.com")  # a dictionary of emails can't reverse it


def test_one_device_across_accounts_and_logout(client: TestClient, sql: Sql) -> None:
    """The fraud signal this table exists for: one browser, many accounts."""
    post_auth(client, "signup", "alex@example.com")
    csrf = client.get("/api/auth/csrf").json()["csrf_token"]
    assert client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 204
    post_auth(client, "signup", "sam@example.com")

    assert sql("SELECT count(DISTINCT device_id), count(*) FROM login_events") == [(1, 2)]
    assert sql("SELECT count(*) FROM devices") == [(1,)]


def test_rate_limited_attempts_are_not_recorded(clean_state: Settings, sql: Sql) -> None:
    settings = clean_state.model_copy(update={"login_attempts_per_ip": 1})
    with TestClient(create_app(settings), headers={"X-Forwarded-For": CLIENT_IP}) as client:
        assert post_auth(client, "login", "nobody@example.com") == 401
        assert post_auth(client, "login", "nobody@example.com") == 429
    assert sql("SELECT count(*) FROM login_events") == [(1,)]
