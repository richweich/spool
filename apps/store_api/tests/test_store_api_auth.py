"""Signup, login, logout and sessions against real Postgres."""

import pytest
from conftest import Sql
from fastapi.testclient import TestClient

from store_api.auth import SESSION_COOKIE

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery"


def use_only_token(client: TestClient, token: str) -> None:
    # Clear first: the jar would otherwise send both the server's cookie and this one.
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, token)


def csrf_headers(client: TestClient) -> dict[str, str]:
    response = client.get("/api/auth/csrf")
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def signup(client: TestClient, email: str = "Alex@Example.com", password: str = PASSWORD) -> None:
    response = client.post("/api/auth/signup", json={"email": email, "password": password})
    assert response.status_code == 201, response.text


def test_signup_logs_in_and_me_returns_the_user(client: TestClient) -> None:
    response = client.post(
        "/api/auth/signup", json={"email": "Alex@Example.com", "password": PASSWORD}
    )
    assert response.status_code == 201
    assert response.json()["email"] == "alex@example.com"  # normalized
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json() == response.json()


def test_password_is_stored_as_an_argon2id_hash(client: TestClient, sql: Sql) -> None:
    signup(client)
    [(stored,)] = sql("SELECT password_hash FROM users")
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored


def test_session_token_is_stored_hashed(client: TestClient, sql: Sql) -> None:
    signup(client)
    token = client.cookies[SESSION_COOKIE]
    [(stored,)] = sql("SELECT token_hash FROM sessions")
    assert stored != token and len(stored) == 64


def test_same_email_in_other_case_is_taken(client: TestClient) -> None:
    signup(client)
    response = client.post(
        "/api/auth/signup", json={"email": "ALEX@example.com", "password": PASSWORD}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "email_taken"


def test_short_password_is_rejected(client: TestClient) -> None:
    response = client.post("/api/auth/signup", json={"email": "a@example.com", "password": "short"})
    assert response.status_code == 422


def test_wrong_password_and_unknown_email_look_identical(client: TestClient) -> None:
    signup(client)
    client.cookies.clear()
    wrong_password = client.post(
        "/api/auth/login", json={"email": "alex@example.com", "password": "not the password"}
    )
    unknown_email = client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "not the password"}
    )
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()


def test_disabled_account_gets_the_same_answer(client: TestClient, sql: Sql) -> None:
    signup(client)
    sql("UPDATE users SET status = 'disabled'")
    response = client.post(
        "/api/auth/login", json={"email": "alex@example.com", "password": PASSWORD}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


def test_login_issues_a_new_session_and_kills_the_old_one(client: TestClient, sql: Sql) -> None:
    signup(client)
    before = client.cookies[SESSION_COOKIE]
    assert (
        client.post(
            "/api/auth/login", json={"email": "alex@example.com", "password": PASSWORD}
        ).status_code
        == 200
    )
    after = client.cookies[SESSION_COOKIE]
    assert after != before
    assert sql("SELECT count(*) FROM sessions") == [(1,)]

    use_only_token(client, before)
    assert client.get("/api/auth/me").status_code == 401


def test_logout_invalidates_the_session_server_side(client: TestClient) -> None:
    signup(client)
    token = client.cookies[SESSION_COOKIE]
    assert client.post("/api/auth/logout", headers=csrf_headers(client)).status_code == 204

    # Replaying the old cookie must fail: logout deleted the session, not just the cookie.
    use_only_token(client, token)
    assert client.get("/api/auth/me").status_code == 401


def test_expired_session_is_rejected(client: TestClient, sql: Sql) -> None:
    signup(client)
    sql("UPDATE sessions SET expires_at = now() - interval '1 second'")
    response = client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"


def test_idle_session_is_rejected(client: TestClient, sql: Sql) -> None:
    signup(client)
    sql("UPDATE sessions SET last_seen_at = now() - interval '8 days'")
    assert client.get("/api/auth/me").status_code == 401


def test_deleting_a_users_sessions_logs_them_out_everywhere(client: TestClient, sql: Sql) -> None:
    signup(client)
    sql("DELETE FROM sessions")  # what an account-takeover response will do
    assert client.get("/api/auth/me").status_code == 401


def test_session_is_null_and_200_when_signed_out(client: TestClient) -> None:
    response = client.get("/api/auth/session")
    assert response.status_code == 200
    assert response.json() == {"user": None}


def test_session_returns_the_signed_in_user(client: TestClient) -> None:
    signup(client)
    me = client.get("/api/auth/me").json()
    assert client.get("/api/auth/session").json() == {"user": me}


def test_session_is_null_not_401_for_an_expired_session(client: TestClient, sql: Sql) -> None:
    signup(client)
    sql("UPDATE sessions SET expires_at = now() - interval '1 second'")
    response = client.get("/api/auth/session")
    assert response.status_code == 200
    assert response.json() == {"user": None}
