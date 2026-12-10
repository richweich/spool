"""CSRF protection (ADR-0004) against real Postgres."""

import pytest
from fastapi.testclient import TestClient
from test_store_api_auth import PASSWORD, csrf_headers, signup

pytestmark = pytest.mark.integration


def test_unsafe_request_with_session_but_no_token_is_refused(client: TestClient) -> None:
    signup(client)
    response = client.post("/api/auth/logout")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert client.get("/api/auth/me").status_code == 200  # the forged logout did nothing


def test_wrong_token_is_refused(client: TestClient) -> None:
    signup(client)
    response = client.post("/api/auth/logout", headers={"X-CSRF-Token": "guessed"})
    assert response.status_code == 403


def test_right_token_is_accepted(client: TestClient) -> None:
    signup(client)
    assert client.post("/api/auth/logout", headers=csrf_headers(client)).status_code == 204


def test_token_changes_with_the_session(client: TestClient) -> None:
    signup(client)
    first = csrf_headers(client)
    login = client.post("/api/auth/login", json={"email": "alex@example.com", "password": PASSWORD})
    assert login.status_code == 200  # login needs no token, even with a session cookie
    assert client.post("/api/auth/logout", headers=first).status_code == 403  # old token is dead
    assert client.post("/api/auth/logout", headers=csrf_headers(client)).status_code == 204


def test_reads_need_no_token(client: TestClient) -> None:
    signup(client)
    assert client.get("/api/auth/me").status_code == 200


def test_cross_site_browser_request_is_refused_even_without_a_session(client: TestClient) -> None:
    # Login CSRF: another site logging the victim into the attacker's account.
    response = client.post(
        "/api/auth/signup",
        json={"email": "a@example.com", "password": PASSWORD},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"


@pytest.mark.parametrize("site", ["same-origin", "none"])
def test_same_origin_and_direct_browser_requests_pass(client: TestClient, site: str) -> None:
    response = client.post(
        "/api/auth/signup",
        json={"email": "a@example.com", "password": PASSWORD},
        headers={"Sec-Fetch-Site": site},
    )
    assert response.status_code == 201


def test_non_browser_clients_without_fetch_metadata_pass(client: TestClient) -> None:
    # The simulator and curl send no Sec-Fetch-Site; they can't be tricked into CSRF.
    signup(client)  # TestClient sends no Fetch-Metadata headers


def test_a_visitor_gets_a_null_token_not_a_401(client: TestClient) -> None:
    # Visitors make unsafe requests too (the cart); asking for a token isn't an auth failure.
    response = client.get("/api/auth/csrf")
    assert response.status_code == 200
    assert response.json() == {"csrf_token": None}
    signup(client)
    client.post("/api/auth/logout", headers=csrf_headers(client))
    assert client.get("/api/auth/csrf").json() == {"csrf_token": None}  # ended sessions too
