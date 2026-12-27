"""Countries and saved addresses against real Postgres."""

from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers, signup

from store_api.addresses_api import MAX_ADDRESSES, AddressIn, normalized_address
from store_api.hashing import sha256_hex
from store_api.shipping import COUNTRIES, COUNTRY_CODES, shipping_cents

ROSE_ST = {
    "name": "Sam Rivera",
    "line1": "12 Rose St.",
    "line2": "Apt 4B",
    "city": "Quezon City",
    "region": "Metro Manila",
    "postal_code": "1100",
    "country": "PH",
}


def test_every_country_has_a_code_zone_and_price() -> None:
    assert tuple(c.code for c in COUNTRIES) == COUNTRY_CODES
    assert shipping_cents("US") == 600
    assert shipping_cents("PH") == 2200


def test_spelling_and_the_recipients_name_dont_change_the_place() -> None:
    a = AddressIn.model_validate(ROSE_ST)
    b = AddressIn.model_validate(
        {**ROSE_ST, "name": "Someone Else", "line1": "12  ROSE ST", "line2": "apt. 4b"}
    )
    c = AddressIn.model_validate({**ROSE_ST, "line2": "Apt 5B"})
    assert normalized_address(a) == normalized_address(b)
    assert normalized_address(a) != normalized_address(c)


@pytest.fixture
def customer(client: TestClient) -> TestClient:
    signup(client)
    return client


def save(client: TestClient, address: dict[str, Any]) -> Any:
    return client.post("/api/addresses", json=address, headers=csrf_headers(client))


@pytest.mark.integration
def test_countries_are_public_with_their_shipping_price(client: TestClient) -> None:
    countries = client.get("/api/countries").json()
    assert len(countries) == len(COUNTRIES)
    assert countries[0] == {
        "code": "US",
        "name": "United States",
        "in_sentence": "the United States",
        "shipping_cents": 600,
    }
    assert {c["code"]: c["in_sentence"] for c in countries}["DE"] == "Germany"


@pytest.mark.integration
def test_a_saved_address_comes_back_newest_first(customer: TestClient) -> None:
    first = save(customer, ROSE_ST)
    assert first.status_code == 201
    second = save(customer, {**ROSE_ST, "line2": None, "country": "JP", "postal_code": "150"})

    listed = customer.get("/api/addresses").json()
    assert [a["id"] for a in listed] == [second.json()["id"], first.json()["id"]]
    assert listed[1] == {"id": first.json()["id"], **ROSE_ST}


@pytest.mark.integration
def test_saving_the_same_address_again_returns_the_existing_one(
    customer: TestClient, sql: Sql
) -> None:
    first = save(customer, ROSE_ST).json()
    again = save(customer, {**ROSE_ST, "name": "sam rivera", "line1": "12 rose st"}).json()
    assert again["id"] == first["id"]
    assert sql("SELECT count(*) FROM addresses") == [(1,)]


@pytest.mark.integration
def test_one_place_with_two_recipients_is_two_addresses_with_one_hash(
    customer: TestClient, sql: Sql
) -> None:
    save(customer, ROSE_ST)
    save(customer, {**ROSE_ST, "name": "Alex Kim"})
    rows = sql("SELECT normalized_hash FROM addresses")
    assert len(rows) == 2
    assert rows[0] == rows[1]
    # Keyed, not a plain hash: a list of known addresses can't be hashed to reverse it.
    assert rows[0][0] != sha256_hex(normalized_address(AddressIn.model_validate(ROSE_ST)))


@pytest.mark.integration
def test_fields_are_trimmed_and_blanks_become_null(customer: TestClient) -> None:
    saved = save(customer, {**ROSE_ST, "name": "  Sam Rivera ", "line2": "  ", "region": ""})
    assert saved.json() | {"id": None} == {
        **ROSE_ST,
        "id": None,
        "line2": None,
        "region": None,
    }


@pytest.mark.integration
@pytest.mark.parametrize(
    "change",
    [{"country": "ZZ"}, {"country": "ph"}, {"line1": " "}, {"postal_code": "x" * 21}],
)
def test_invalid_addresses_are_rejected(customer: TestClient, change: dict[str, Any]) -> None:
    assert save(customer, {**ROSE_ST, **change}).status_code == 422


@pytest.mark.integration
def test_an_account_can_save_only_so_many(customer: TestClient) -> None:
    for n in range(MAX_ADDRESSES):
        assert save(customer, {**ROSE_ST, "postal_code": str(1000 + n)}).status_code == 201
    response = save(customer, {**ROSE_ST, "postal_code": "9999"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "address_limit"


@pytest.mark.integration
def test_removing_an_address_only_touches_your_own(customer: TestClient, sql: Sql) -> None:
    mine = save(customer, ROSE_ST).json()["id"]
    sql("INSERT INTO users (email, password_hash) VALUES ('other@example.com', 'x')")
    sql(
        "INSERT INTO addresses (user_id, name, line1, city, postal_code, country,"
        " normalized_hash, created_at) SELECT id, 'O', 'L', 'C', 'P', 'US', 'h', now()"
        " FROM users WHERE email = 'other@example.com'"
    )
    [(theirs,)] = sql("SELECT id FROM addresses WHERE name = 'O'")

    headers = csrf_headers(customer)
    assert customer.delete(f"/api/addresses/{theirs}", headers=headers).status_code == 204
    assert customer.delete(f"/api/addresses/{mine}", headers=headers).status_code == 204
    assert customer.delete(f"/api/addresses/{mine}", headers=headers).status_code == 204
    assert sql("SELECT name FROM addresses") == [("O",)]


@pytest.mark.integration
def test_addresses_need_a_login_and_a_csrf_token(client: TestClient) -> None:
    assert client.get("/api/addresses").status_code == 401
    assert client.post("/api/addresses", json=ROSE_ST).status_code == 401
    signup(client)
    assert client.post("/api/addresses", json=ROSE_ST).status_code == 403


@pytest.mark.integration
def test_deleting_a_user_deletes_their_addresses(customer: TestClient, sql: Sql) -> None:
    save(customer, ROSE_ST)
    sql("DELETE FROM users")
    assert sql("SELECT count(*) FROM addresses") == [(0,)]
