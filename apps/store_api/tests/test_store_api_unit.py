"""Fast tests: no database. Postgres is pointed at a closed port."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from store_api.app import create_app
from store_api.openapi import SCHEMA_PATH, render_schema
from store_api.settings import Settings


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(
        db_host="127.0.0.1",
        db_port=1,
        db_password=SecretStr("pw"),
        identifier_hmac_key=SecretStr("key"),
        readiness_timeout_seconds=1,
    )
    with TestClient(create_app(settings)) as client:
        yield client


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
        db_host="db", db_password=SecretStr("hunter2"), identifier_hmac_key=SecretStr("k3y-s3cret")
    )
    assert "hunter2" not in repr(settings)
    assert "k3y-s3cret" not in repr(settings)
    assert "hunter2" not in repr(settings.database_url())


def test_version_is_served_under_api(client: TestClient) -> None:
    assert client.get("/api/version").json() == {"name": "store-api", "version": "0.1.0"}


def test_committed_openapi_schema_matches_the_code() -> None:
    # The web app's API types are generated from this file, so a stale copy hides API changes.
    assert SCHEMA_PATH.read_text() == render_schema(), "Schema is stale: run `make api-client`"
