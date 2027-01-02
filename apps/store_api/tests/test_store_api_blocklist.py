"""The blocklist's source of truth (S6, ADR-0031): a reviewer rejecting an order blocks what they
ticked, as the same hashes PayGuard gets in `/decide`, and an admin can take an entry off again.
Every change is a `blocklist.changed` event on `store.blocklist`, keyed by what it blocks.
Real Postgres, on the flower tests' fixed clock, with the review tests' held order.
"""

import json
import uuid
from typing import Any

import pytest
from conftest import LAMP, FakeRisk, Sql
from fastapi.testclient import TestClient
from test_store_api_admin import ADMIN, audit, promote
from test_store_api_auth import csrf_headers, signup
from test_store_api_checkout import save_address
from test_store_api_flowers import FRIDAY, GERMANY, FixedClock, florist
from test_store_api_gift_cards import checkout as checkout_cards
from test_store_api_gift_cards import put_in_cart, shop
from test_store_api_pay import pay, provider
from test_store_api_redemption import address, card_id, checkout, code, pay_without_card, sam
from test_store_api_review_decision import DEADLINE, at_deadline, decide, held, reviewer
from test_store_api_review_hold import mixed_order
from test_store_api_risk import use

from payguard.common.risk import RiskRequest
from payguard.common.schemas import BLOCKLIST_TOPIC, BlocklistChangedEvent, parse_blocklist_event
from store_api.app import create_app
from store_api.blocklist import KINDS
from store_api.models import BLOCK_KINDS
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = [
    "address", "card_id", "code", "florist", "held", "mixed_order", "reviewer", "sam", "shop",
]  # fmt: skip
pytestmark = pytest.mark.integration

NOTE = "Stolen card: the bank confirmed it"


def reject(client: TestClient, order_id: str, block: list[str], note: str = NOTE) -> Any:
    return client.post(
        f"/api/admin/reviews/{order_id}/decision",
        json={"decision": "reject", "note": note, "block": block},
        headers=csrf_headers(client),
    )


def remove(client: TestClient, entry_id: str, note: str = "Shared family laptop") -> Any:
    return client.post(
        f"/api/admin/blocklist/{entry_id}/removal",
        json={"note": note},
        headers=csrf_headers(client),
    )


def entries(sql: Sql) -> dict[str, tuple[str, bool]]:
    rows = sql("SELECT kind, value_hash, removed_at IS NOT NULL FROM blocklist")
    assert len({kind for kind, *_ in rows}) == len(rows), "one row per kind in these tests"
    return {kind: (value_hash, removed) for kind, value_hash, removed in rows}


def changes(sql: Sql) -> list[BlocklistChangedEvent]:
    rows = sql(
        "SELECT topic, key, value FROM outbox_events"
        " WHERE value->>'event_type' = 'blocklist.changed' ORDER BY id"
    )
    found = []
    for topic, key, value in rows:
        event = parse_blocklist_event(json.dumps(value))
        assert topic == BLOCKLIST_TOPIC
        assert key == f"{event.payload.kind}:{event.payload.value_hash}"
        found.append(event)
    return found


def risk_request(shop: TestClient) -> RiskRequest:
    request: RiskRequest = shop.app.state.risk_service.requests[-1]  # type: ignore[attr-defined]
    return request


def test_the_kinds_match_the_table() -> None:
    assert KINDS == BLOCK_KINDS


def test_a_reject_blocks_what_was_ticked_as_the_hashes_payguard_checks(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql
) -> None:
    request = risk_request(shop)

    decided = reject(reviewer, held, ["user", "card", "address", "device"])

    assert decided.status_code == 200, decided.text
    assert decided.json()["blocked"] == ["card", "device", "user", "address"]
    assert decided.json()["order_status"] == "canceled"
    # The values PayGuard's blocklist rule looks up (serving/history.py): a hit on the next try.
    assert request.card is not None
    assert entries(sql) == {
        "card": (request.card.fingerprint_hash, False),
        "device": (request.device.id_hash, False),
        "user": (request.user.id_hash, False),
        "address": (request.shipping.address_hash, False),
    }
    events = changes(sql)
    assert [(e.payload.kind, e.payload.blocked) for e in events] == [
        ("card", True), ("device", True), ("user", True), ("address", True)
    ]  # fmt: skip
    assert {e.payload.order_id for e in events} == {uuid.UUID(held)}
    assert {e.event_time for e in events} == {FRIDAY}
    [(ids,)] = sql("SELECT array_agg(id ORDER BY kind) FROM blocklist")
    actions = [(action, note) for _, action, _, note, _ in audit(sql)]
    assert actions == [("review.reject", NOTE)] + [("blocklist.add", NOTE)] * 4
    assert sorted(target for _, action, target, _, _ in audit(sql) if action != "review.reject") \
        == sorted(ids)  # fmt: skip


def test_a_reject_blocks_nothing_unless_asked(reviewer: TestClient, held: str, sql: Sql) -> None:
    assert decide(reviewer, held, "reject").json()["blocked"] == []
    assert entries(sql) == {}
    assert changes(sql) == []


def test_an_approve_cant_block(reviewer: TestClient, held: str, sql: Sql) -> None:
    approved = reviewer.post(
        f"/api/admin/reviews/{held}/decision",
        json={"decision": "approve", "note": "Fine", "block": ["card"]},
        headers=csrf_headers(reviewer),
    )
    assert approved.status_code == 422
    assert sql("SELECT status FROM orders") == [("in_review",)]


def test_blocking_what_the_order_doesnt_have_changes_nothing(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    """Gift cards paid it all: no card to block. Refused before the order is touched."""
    sql("UPDATE products SET price_cents = 1000 WHERE id = :id", {"id": LAMP})
    order = checkout(sam, address, code).json()
    sam.app.state.risk_service = FakeRisk("review")  # type: ignore[attr-defined]
    assert pay_without_card(sam, order["id"]).json()["status"] == "in_review"
    with TestClient(create_app(db_settings, clock=FixedClock())) as admin:
        signup(admin, email=ADMIN)
        assert promote(db_settings, ADMIN)
        refused = reject(admin, order["id"], ["user", "card"])
        detail = admin.get(f"/api/admin/reviews/{order['id']}").json()

    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "nothing_to_block"
    assert sql("SELECT status FROM orders WHERE id = :id", {"id": order["id"]}) == [("in_review",)]
    assert entries(sql) == {}
    assert detail["blockable"] == ["device", "user", "address"]


def test_something_blocked_already_stays_one_entry(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql
) -> None:
    assert reject(reviewer, held, ["user"]).json()["blocked"] == ["user"]
    put_in_cart(shop, LAMP)
    second = checkout_cards(shop, save_address(shop, GERMANY)).json()["id"]
    use(shop, FakeRisk("review"))
    assert pay(shop, second).json()["status"] == "in_review"

    assert reject(reviewer, second, ["user"]).json()["blocked"] == ["user"]  # as it was

    assert len(sql("SELECT 1 FROM blocklist")) == 1
    assert len(changes(sql)) == 1


def test_an_admin_sees_the_blocklist_and_can_take_an_entry_off(
    shop: TestClient, reviewer: TestClient, held: str, sql: Sql
) -> None:
    reject(reviewer, held, ["card", "device", "address"])
    shown = reviewer.get("/api/admin/blocklist").json()
    by_kind = {entry["kind"]: entry for entry in shown}
    card, device = by_kind["card"], by_kind["device"]
    assert card["order_id"] == held
    assert card["customer_email"] == "alex@example.com"
    assert card["added_by"] == ADMIN
    assert card["note"] == NOTE
    assert card["card"] == {"brand": "visa", "country": "US", "funding": "credit"}
    assert by_kind["address"]["place"] == "Berlin, DE"
    assert device["browser"] == "Other"  # the test client's user agent

    removed = remove(reviewer, device["id"])

    assert removed.status_code == 204, removed.text
    assert entries(sql)["device"][1] is True
    assert [e["kind"] for e in reviewer.get("/api/admin/blocklist").json()] == ["card", "address"]
    last = changes(sql)[-1]
    assert (last.payload.kind, last.payload.blocked) == ("device", False)
    assert str(last.payload.entry_id) == device["id"]
    assert audit(sql)[-1][1:4] == (
        "blocklist.remove",
        uuid.UUID(device["id"]),
        "Shared family laptop",
    )
    review = reviewer.get(f"/api/admin/reviews/{held}").json()
    assert [(b["kind"], b["removed_at"] is not None) for b in review["blocks"]] == [
        ("card", False), ("device", True), ("address", False)
    ]  # fmt: skip

    assert remove(reviewer, device["id"]).status_code == 409
    assert remove(reviewer, str(uuid.uuid4())).status_code == 404
    assert len(changes(sql)) == 4  # nothing more


def test_the_review_says_what_a_reject_could_block(reviewer: TestClient, held: str) -> None:
    review = reviewer.get(f"/api/admin/reviews/{held}").json()
    assert review["blockable"] == ["card", "device", "user", "address"]
    assert review["blocks"] == []


def test_nobody_deciding_in_time_blocks_nothing(
    shop: TestClient, held: str, sql: Sql, db_settings: Settings
) -> None:
    assert len(at_deadline(db_settings, provider(shop), DEADLINE)) == 1
    assert entries(sql) == {}


def test_customers_cant_see_or_change_the_blocklist(
    shop: TestClient, reviewer: TestClient, held: str
) -> None:
    reject(reviewer, held, ["card"])
    [entry] = reviewer.get("/api/admin/blocklist").json()
    assert shop.get("/api/admin/blocklist").status_code == 403
    assert remove(shop, entry["id"]).status_code == 403
