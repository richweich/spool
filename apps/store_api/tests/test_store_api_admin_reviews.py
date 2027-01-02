"""What an admin reads to decide a review (admin_reviews.py): the open queue, most urgent first,
and one review with its order. Real Postgres, on the flower tests' fixed clock (a Friday)."""

from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import LAMP, FakeRisk, Sql
from fastapi.testclient import TestClient
from test_store_api_admin import ADMIN
from test_store_api_auth import csrf_headers, signup
from test_store_api_cart_api import add
from test_store_api_checkout import save_address
from test_store_api_flowers import FRIDAY, GERMANY, PEONIES, FixedClock, florist
from test_store_api_flowers import checkout as checkout_flowers
from test_store_api_gift_cards import shop
from test_store_api_pay import pay
from test_store_api_redemption import address, card_id, code, sam
from test_store_api_review_decision import decide, held, reviewer
from test_store_api_review_hold import mixed_order

from store_api.app import create_app
from store_api.orders import REVIEW_FOR
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = [
    "address",
    "card_id",
    "code",
    "florist",
    "held",
    "mixed_order",
    "reviewer",
    "sam",
    "shop",
]
pytestmark = pytest.mark.integration

TUESDAY = "2027-01-12"  # flowers in Germany: the florist needs a day, so Monday at midnight


@pytest.fixture
def flowers(shop: TestClient, held: str) -> str:
    """Peonies for Tuesday, in review after the mixed order (same customer, placed later)."""
    add(shop, PEONIES, headers=csrf_headers(shop))
    order = checkout_flowers(shop, save_address(shop, GERMANY), TUESDAY)
    assert order.status_code == 201, order.text
    assert pay(shop, order.json()["id"]).json()["status"] == "in_review"
    return str(order.json()["id"])


def queue(client: TestClient) -> Any:
    response = client.get("/api/admin/reviews")
    assert response.status_code == 200, response.text
    return response.json()


def at(value: str) -> datetime:
    return datetime.fromisoformat(value)


def test_flowers_the_florist_needs_sooner_come_first(
    reviewer: TestClient, held: str, flowers: str
) -> None:
    first, second = queue(reviewer)

    assert (first["order_id"], second["order_id"]) == (flowers, held)
    assert at(first["due_at"]) == datetime(2027, 1, 11, tzinfo=UTC)  # Tuesday, less a day
    assert first["flowers_on"] == TUESDAY
    # No flowers: due when the store would reject it itself.
    assert at(second["due_at"]) == at(second["decide_by"]) == FRIDAY + REVIEW_FOR
    assert second["flowers_on"] is None
    assert (second["total_cents"], second["gift_cards_cents"], second["countries"]) == (
        second["card_amount_cents"],
        5000,
        ["DE"],
    )
    assert (second["rules_fired"], second["fallback_used"]) == (["test_rule"], False)


def test_flowers_after_the_deadline_dont_jump_the_queue(
    reviewer: TestClient, shop: TestClient, held: str, sql: Sql
) -> None:
    """Flowers for a month from now are due at the store's deadline, like anything else."""
    add(shop, PEONIES, headers=csrf_headers(shop))
    later = checkout_flowers(shop, save_address(shop, GERMANY), "2027-02-05").json()["id"]
    assert pay(shop, later).json()["status"] == "in_review"
    sql(  # held an hour after the first (the test clock stands still)
        "UPDATE reviews SET opened_at = opened_at + interval '1 hour',"
        " decide_by = decide_by + interval '1 hour' WHERE order_id = :id",
        {"id": later},
    )

    assert [r["order_id"] for r in queue(reviewer)] == [held, later]


def test_a_decided_review_leaves_the_queue_and_can_still_be_read(
    reviewer: TestClient, held: str
) -> None:
    assert decide(reviewer, held, "approve", "Called the customer").status_code == 200
    assert queue(reviewer) == []

    shown = reviewer.get(f"/api/admin/reviews/{held}").json()
    assert (shown["decision"], shown["decided_by"], shown["note"], shown["order_status"]) == (
        "approve",
        ADMIN,
        "Called the customer",
        "paid",
    )
    assert at(shown["decided_at"]) == FRIDAY


def test_a_review_shows_what_to_decide_on(
    reviewer: TestClient, shop: TestClient, held: str, flowers: str, sql: Sql
) -> None:
    shown = reviewer.get(f"/api/admin/reviews/{flowers}").json()

    assert (shown["decision"], shown["decided_by"], shown["note"]) == (None, None, None)
    assert shown["order_status"] == "in_review"
    assert [(i["title"], i["quantity"]) for i in shown["items"]] == [
        ("peonies", 1)
    ]  # the test catalog titles it by its slug
    [shipment] = shown["shipments"]
    assert (shipment["kind"], shipment["country"], shipment["delivery_date"]) == (
        "flowers",
        "DE",
        TUESDAY,
    )
    assert shipment["other_accounts_here"] == 0
    assert shown["card"] == {"brand": "visa", "country": "US", "funding": "credit"}
    assert shown["risk"]["reasons"] == [{"rule": "test_rule", "detail": "because"}]
    assert (
        shown["customer"]["email"] == sql("SELECT email FROM users WHERE role = 'customer'")[0][0]
    )
    # The customer's other order: the mixed one, still waiting.
    assert [(o["order_id"], o["status"]) for o in shown["customer"]["other_orders"]] == [
        (held, "in_review")
    ]
    assert shown["gift_cards"] == []
    held_shown = reviewer.get(f"/api/admin/reviews/{held}").json()
    assert held_shown["gift_cards"] == [
        {"initial_cents": 5000, "recipient_email": "sam@example.com"}
    ]
    assert [o["order_id"] for o in held_shown["customer"]["other_orders"]] == [flowers]


def test_an_address_other_accounts_use_is_counted(
    reviewer: TestClient, shop: TestClient, held: str, clean_state: Settings
) -> None:
    """Two more accounts had things sent to the same address: a drop address looks like that."""
    for number in range(2):
        app = create_app(clean_state, clock=FixedClock(), risk_service=FakeRisk())
        with TestClient(app) as other:
            signup(other, email=f"other{number}@example.com")
            add(other, LAMP, headers=csrf_headers(other))
            order = checkout_flowers(other, save_address(other, GERMANY), None)
            assert order.status_code == 201, order.text

    [shipment] = reviewer.get(f"/api/admin/reviews/{held}").json()["shipments"]
    assert shipment["other_accounts_here"] == 2


def test_only_admins_see_reviews(shop: TestClient, held: str) -> None:
    assert shop.get("/api/admin/reviews").status_code == 403
    assert shop.get(f"/api/admin/reviews/{held}").status_code == 403


def test_an_order_never_reviewed_has_no_review(reviewer: TestClient) -> None:
    missing = reviewer.get("/api/admin/reviews/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "review_not_found"
