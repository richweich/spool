"""Fast tests: no database. Postgres is pointed at a closed port."""

import json
from collections.abc import Iterator
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from store_api.app import create_app
from store_api.openapi import SCHEMA_PATH, render_schema
from store_api.ratelimit import LocalCounters
from store_api.settings import Settings
from store_api.shipping import flower_window
from store_api.text import UnsafeText, clean_engraving, clean_text


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(
        db_host="127.0.0.1",
        db_port=1,
        db_password=SecretStr("pw"),
        identifier_hmac_key=SecretStr("key"),
        payment_provider="fake",
        readiness_timeout_seconds=1,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def test_payments_config_names_the_provider_and_its_public_key(client: TestClient) -> None:
    assert client.get("/api/payments/config").json() == {
        "provider": "fake",
        "publishable_key": None,
    }

    stripe_settings = Settings(
        db_host="127.0.0.1",
        db_port=1,
        db_password=SecretStr("pw"),
        identifier_hmac_key=SecretStr("key"),
        payment_provider="stripe",
        stripe_secret_key=SecretStr("sk_test_abc"),
        stripe_publishable_key="pk_test_abc",
        stripe_webhook_secret=SecretStr("whsec_abc"),
    )
    with TestClient(create_app(stripe_settings)) as stripe_client:
        config = stripe_client.get("/api/payments/config").json()
    assert config == {"provider": "stripe", "publishable_key": "pk_test_abc"}  # never the secret


def test_healthz_does_not_need_the_database(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_is_503_when_the_database_is_down(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "reason": "database"}


def test_request_id_is_echoed_or_generated(client: TestClient) -> None:
    assert client.get("/healthz", headers={"x-request-id": "abc"}).headers["x-request-id"] == "abc"
    assert len(client.get("/healthz").headers["x-request-id"]) == 32


def test_metrics_label_by_route_template_not_raw_path(client: TestClient) -> None:
    client.get("/healthz")
    client.get("/no/such/page")
    body = client.get("/metrics").text
    assert 'http_requests_total{method="GET",route="/healthz",status="200"}' in body
    assert 'route="unmatched",status="404"' in body
    assert "/no/such/page" not in body


def test_password_never_appears_in_settings_or_url_repr() -> None:
    settings = Settings(
        db_host="db",
        db_password=SecretStr("hunter2"),
        identifier_hmac_key=SecretStr("k3y-s3cret"),
        payment_provider="fake",
    )
    assert "hunter2" not in repr(settings)
    assert "k3y-s3cret" not in repr(settings)
    assert "hunter2" not in repr(settings.database_url())


def test_version_is_served_under_api(client: TestClient) -> None:
    assert client.get("/api/version").json() == {"name": "store-api", "version": "0.1.0"}


def test_committed_openapi_schema_matches_the_code() -> None:
    # The web app's API types are generated from this file, so a stale copy hides API changes.
    assert SCHEMA_PATH.read_text() == render_schema(), "Schema is stale: run `make api-client`"


def test_validation_error_is_in_store_format_and_never_echoes_input(client: TestClient) -> None:
    response = client.post("/api/auth/signup", json={"email": "not-an-email", "password": "hunt2"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_failed"
    assert {field["field"] for field in error["fields"]} == {"email", "password"}
    assert "hunt2" not in response.text  # FastAPI's default returns it as `input`
    assert "not-an-email" not in response.text


def test_malformed_json_is_a_body_error(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login", content=b'{"email": ', headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert [f["field"] for f in response.json()["error"]["fields"]] == ["body"]


def test_unknown_route_and_method_are_in_store_format(client: TestClient) -> None:
    missing = client.get("/api/nope")
    assert missing.status_code == 404
    assert missing.json() == {"error": {"code": "not_found", "message": "Not found."}}

    wrong_method = client.delete("/api/version")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "method_not_allowed"
    assert wrong_method.headers["allow"] == "GET"


def test_unhandled_exception_is_a_generic_500(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    def boom() -> None:
        raise RuntimeError("secret internals: db password is hunter2")

    app.add_api_route("/api/boom", boom)
    with TestClient(app, raise_server_exceptions=False) as quiet:
        response = quiet.get("/api/boom")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "hunter2" not in response.text


def test_openapi_documents_the_store_validation_error() -> None:
    schema = json.loads(render_schema())
    schemas = schema["components"]["schemas"]
    assert "HTTPValidationError" not in schemas
    assert "fields" in schemas["ValidationErrorDetail"]["properties"]
    signup_422 = schema["paths"]["/api/auth/signup"]["post"]["responses"]["422"]
    assert signup_422["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ValidationErrorResponse"
    }


class Ticks:
    """A clock for LocalCounters that moves only when told to."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_local_counters_count_a_fixed_window() -> None:
    ticks = Ticks()
    counters = LocalCounters(now=ticks)
    assert counters.hit("k", 60) == (1, 60)
    ticks.now += 59.5
    assert counters.hit("k", 60) == (2, 1)  # same window: it ends 60 s after the first hit
    assert counters.count("k") == (2, 1)  # reading doesn't count
    ticks.now += 0.5
    assert counters.count("k") == (0, 0)
    assert counters.hit("k", 60) == (1, 60)  # a new window


def test_local_counters_reset_forgets_a_key() -> None:
    counters = LocalCounters(now=Ticks())
    counters.hit("k", 60)
    counters.reset("k")
    assert counters.count("k") == (0, 0)


def test_local_counters_stay_bounded_dropping_expired_windows_first() -> None:
    ticks = Ticks()
    counters = LocalCounters(max_keys=3, now=ticks)
    counters.hit("short", 10)
    counters.hit("old", 600)
    counters.hit("new", 600)
    ticks.now += 20  # "short" has expired
    counters.hit("next", 600)
    assert [counters.count(k)[0] for k in ("old", "new", "next")] == [1, 1, 1]
    counters.hit("more", 600)  # nothing expired: the oldest window goes
    assert [counters.count(k)[0] for k in ("old", "new", "next", "more")] == [0, 1, 1, 1]


COUPLE = "👩\u200d❤\ufe0f\u200d👨"  # joined with zero-width joiners and a variation selector
ENGLAND = "🏴\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"  # tag characters


@pytest.mark.parametrize(
    ("typed", "kept"),
    [
        ("  Happy birthday!  ", "Happy birthday!"),
        ("Line one   \r\nLine two\r\n\r\n", "Line one\nLine two"),
        ("Tab\tpasted", "Tab pasted"),
        ("Cafe\u0301", "Caf\u00e9"),  # e + combining accent: one character after NFC
        (f"Us {COUPLE} forever", f"Us {COUPLE} forever"),
        (f"Go {ENGLAND}", f"Go {ENGLAND}"),
        ("<b>not markup</b>", "<b>not markup</b>"),  # kept as typed, escaped where shown
        ("   \n\t", None),
    ],
)
def test_clean_text_keeps_what_people_type(typed: str, kept: str | None) -> None:
    assert clean_text(typed, max_length=250, max_lines=6) == kept


@pytest.mark.parametrize(
    ("typed", "reason"),
    [
        ("evil\u202etxt.exe", "hidden or special"),  # right-to-left override
        ("isolate\u2066x\u2069", "hidden or special"),
        ("zero\u200bwidth", "hidden or special"),  # zero-width space: invisible
        ("null\x00", "hidden or special"),
        ("x" * 11, "Keep it to 10 characters."),
        ("a\nb\nc", "Keep it to 2 lines."),
    ],
)
def test_clean_text_refuses_what_would_hide_or_overflow(typed: str, reason: str) -> None:
    with pytest.raises(UnsafeText, match=reason):
        clean_text(typed, max_length=10, max_lines=2)


@pytest.mark.parametrize(
    ("country_code", "today", "earliest"),
    [
        ("DE", date(2027, 1, 7), date(2027, 1, 8)),  # Thursday: next day
        ("DE", date(2027, 1, 9), date(2027, 1, 11)),  # Saturday: Sunday closed, so Monday
        ("US", date(2027, 1, 9), date(2027, 1, 10)),  # US florists deliver on Sundays
        ("PH", date(2027, 1, 7), date(2027, 1, 9)),  # two days' lead
        ("IN", date(2027, 1, 8), date(2027, 1, 11)),  # two days lands on Sunday: Monday
    ],
)
def test_the_earliest_flower_day_follows_the_countrys_florists(
    country_code: str, today: date, earliest: date
) -> None:
    window = flower_window(country_code, today)
    assert window.earliest == earliest
    assert window.latest == today + timedelta(days=60)


def test_a_flower_day_is_checked_against_the_window() -> None:
    window = flower_window("DE", date(2027, 1, 8))  # Friday
    assert window.problem(date(2027, 1, 9), "Germany") is None
    assert window.problem(date(2027, 3, 9), "Germany") is None  # the last day still counts
    assert window.problem(date(2027, 1, 10), "Germany") == (
        "Florists in Germany don't deliver on Sundays. Pick another day."
    )


@pytest.mark.parametrize(
    ("typed", "engraved"),
    [
        ("  A   &  S ", "A & S"),
        ("two\nlines", "two lines"),
        ("52.5200° N, 13.4050° E", "52.5200° N, 13.4050° E"),
        ("Jos\u00e9 ♥\ufe0f Ni\u00f1a", "Jos\u00e9 ♥ Ni\u00f1a"),  # a phone's heart, as plain ♥
        ("愛してる", "愛してる"),
        ("मेरी जान", "मेरी जान"),  # vowel signs are marks, not letters
        ("12/06/2021", "12/06/2021"),
        (" \n ", None),
    ],
)
def test_an_engraving_is_one_line_of_what_can_be_cut(typed: str, engraved: str | None) -> None:
    assert clean_engraving(typed) == engraved


@pytest.mark.parametrize("typed", ["Us ❤️", "🌙", "$100", "a|b", "<b>Us</b>"])
def test_emoji_and_odd_symbols_cant_be_engraved(typed: str) -> None:
    with pytest.raises(UnsafeText, match="not emoji or symbols"):
        clean_engraving(typed)
