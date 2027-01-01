"""The risk decision in `/pay` (S6, ADR-0028): what the store sends PayGuard, what it does with
each answer, the fallback when there is none, and the real decision service in-process."""

import asyncio
import uuid
from typing import Any

import httpx2
import pytest
from conftest import LAMP, MUG, Sql
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from test_store_api_auth import csrf_headers, signup
from test_store_api_cart_api import add
from test_store_api_checkout import checkout, customer, save_address
from test_store_api_pay import order_id, pay, provider

from payguard.common.risk import Reason, RiskDecision, RiskRequest
from payguard.serving.app import create_app as create_payguard
from payguard.serving.settings import Settings as PayGuardSettings
from store_api.risk import (
    HttpRiskService,
    RiskUnavailable,
    email_domain_type,
    fallback,
    user_agent_family,
)
from store_api.settings import Settings

pytestmark = pytest.mark.integration

__all__ = ["customer", "order_id"]  # fixtures, imported so pytest finds them here too


class FakeRisk:
    """Answers with `decision`, or raises `unavailable`; keeps every request it got."""

    def __init__(self, decision: str = "allow", unavailable: RiskUnavailable | None = None) -> None:
        self.decision = decision
        self.unavailable = unavailable
        self.requests: list[RiskRequest] = []

    async def decide(self, request: RiskRequest) -> RiskDecision:
        self.requests.append(request)
        if self.unavailable is not None:
            raise self.unavailable
        rules = [] if self.decision == "allow" else ["test_rule"]
        return RiskDecision(
            decision=self.decision,  # type: ignore[arg-type]
            score=None,
            rules_fired=rules,
            reasons=[Reason(rule=rule, detail="because") for rule in rules],
            model_version="rules/1",
            latency_ms=1,
        )

    async def aclose(self) -> None:
        return None


def use(client: TestClient, risk: Any) -> Any:
    client.app.state.risk_service = risk  # type: ignore[attr-defined]
    return risk


def decisions(sql: Sql) -> list[tuple[Any, ...]]:
    return sql(
        "SELECT decision, rules_fired, model_version, fallback_used, fallback_reason"
        " FROM risk_decisions ORDER BY decided_at"
    )


def risk_events(sql: Sql) -> list[dict[str, Any]]:
    return [
        value["payload"]
        for (value,) in sql(
            "SELECT value FROM outbox_events WHERE value->>'event_type' = 'risk.decided'"
        )
    ]


def test_payguard_gets_what_the_store_knows(customer: TestClient, order_id: str, sql: Sql) -> None:
    risk = use(customer, FakeRisk())
    assert pay(customer, order_id).json()["status"] == "paid"

    [request] = risk.requests
    order = request.order
    assert order.id == uuid.UUID(order_id)
    assert (order.total_cents, order.card_amount_cents, order.item_count) == (7450, 7450, 3)
    assert (order.max_item_price_cents, order.categories) == (4000, ["distance-lamps"])
    assert (order.promo_code_used, order.gift_card_cents_bought) == (True, 0)
    assert order.has_personalization is False
    # The same hashes as the store's own rows and events, so PayGuard's data joins with them.
    [(card_hash, address_hash)] = sql(
        "SELECT p.card_fingerprint_hash, s.address_hash FROM payments p JOIN shipments s"
        " ON s.order_id = p.order_id"
    )
    assert request.card is not None and request.card.fingerprint_hash == card_hash
    assert request.shipping.address_hash == address_hash
    [(created,)] = sql(
        "SELECT value FROM outbox_events WHERE value->>'event_type' = 'order.created'"
    )
    assert request.user.id_hash == created["payload"]["user_id_hash"]
    assert request.device.id_hash == created["payload"]["actor"]["device_id_hash"]
    shipping, user, session = request.shipping, request.user, request.session
    assert (shipping.ship_countries, shipping.recipient_seen_before_by_user) == (["PH"], False)
    assert shipping.address_saved_days_ago is not None and shipping.address_saved_days_ago < 0.01
    assert (user.email_domain_type, user.prior_paid_orders, user.prior_disputes) == ("other", 0, 0)
    assert user.account_age_days < 0.01
    assert (session.address_added_last_day, session.logins_last_hour) == (True, 0)  # signup only
    assert "example.com" not in request.model_dump_json()  # no raw email, ever

    assert decisions(sql) == [("allow", [], "rules/1", False, None)]
    [event] = risk_events(sql)
    assert (event["order_id"], event["decision"], event["fallback_used"]) == (
        order_id,
        "allow",
        False,
    )


def test_a_blocked_attempt_is_declined_without_charging(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    use(customer, FakeRisk("block"))
    response = pay(customer, order_id)
    assert response.json() == {
        "order_id": order_id,
        "status": "declined",
        "client_secret": None,
        "message": "Your card was declined. Try another card.",  # same words as a bank decline
    }
    assert provider(customer).confirm_calls == 0  # the card network never saw it
    assert sql("SELECT count(*) FROM payments") == [(0,)]
    assert sql("SELECT status FROM orders") == [("declined",)]
    assert sql("SELECT used FROM promo_codes") == [(0,)]  # the promo use is given back
    assert decisions(sql) == [("block", ["test_rule"], "rules/1", False, None)]
    assert risk_events(sql)[0]["decision"] == "block"


def test_a_block_cancels_a_payment_an_earlier_attempt_left_open(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    use(customer, FakeRisk())
    assert pay(customer, order_id, card="fake_unavailable").status_code == 503  # no answer
    assert sql("SELECT status FROM payments") == [("pending",)]
    use(customer, FakeRisk("block"))
    assert pay(customer, order_id).json()["status"] == "declined"
    assert sql("SELECT status FROM payments") == [("canceled",)]
    assert sql("SELECT status FROM orders") == [("canceled",)]


def test_review_is_recorded_and_for_now_proceeds(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    use(customer, FakeRisk("review"))
    assert pay(customer, order_id).json()["status"] == "paid"  # until the review hold exists
    assert decisions(sql)[0][0] == "review"


def test_without_an_answer_a_big_order_falls_back_to_review(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    use(customer, FakeRisk(unavailable=RiskUnavailable("timeout", "slow")))
    assert pay(customer, order_id).json()["status"] == "paid"
    assert decisions(sql) == [("review", ["fallback_review"], "fallback/1", True, "timeout")]
    assert risk_events(sql)[0]["fallback_used"] is True


def test_without_an_answer_a_small_order_is_allowed(shop: TestClient, sql: Sql) -> None:
    signup(shop)
    add(shop, MUG, headers=csrf_headers(shop))
    new_order = checkout(shop, save_address(shop)).json()
    assert new_order["card_amount_cents"] <= 4000
    use(shop, FakeRisk(unavailable=RiskUnavailable("unavailable", "503")))
    assert pay(shop, new_order["id"]).json()["status"] == "paid"
    assert decisions(sql) == [
        ("allow", ["fallback_small_order"], "fallback/1", True, "unavailable")
    ]


def test_the_fallback_never_blocks_and_always_reviews_gift_cards(
    customer: TestClient, order_id: str
) -> None:
    risk = use(customer, FakeRisk())
    pay(customer, order_id)
    request = risk.requests[0]

    def decided(**changes: int) -> str:
        order = request.order.model_copy(update=changes)
        return fallback(request.model_copy(update={"order": order}), 1).decision

    assert decided(card_amount_cents=100, gift_card_cents_bought=2500) == "review"  # gift cards
    assert decided(card_amount_cents=4000) == "allow"
    assert decided(card_amount_cents=4001) == "review"


# --- the HTTP client: deadline and bad answers ------------------------------------------------


def ask(handler: Any, request: RiskRequest, timeout: float = 0.15) -> RiskDecision:
    async def run() -> RiskDecision:
        service = HttpRiskService(
            "http://payguard", timeout, transport=httpx2.MockTransport(handler)
        )
        try:
            return await service.decide(request)
        finally:
            await service.aclose()

    return asyncio.run(run())


@pytest.fixture
def risk_request(customer: TestClient, order_id: str) -> RiskRequest:
    risk = use(customer, FakeRisk())
    pay(customer, order_id)
    request: RiskRequest = risk.requests[0]
    return request


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (503, b"{}", "unavailable"),
        (500, b"oops", "error"),
        (200, b'{"decision": "maybe"}', "error"),
    ],
)
def test_a_bad_answer_is_no_answer(
    risk_request: RiskRequest, status: int, body: bytes, reason: str
) -> None:
    with pytest.raises(RiskUnavailable) as raised:
        ask(lambda _: httpx2.Response(status, content=body), risk_request)
    assert raised.value.reason == reason


def test_an_unreachable_payguard_is_unavailable(risk_request: RiskRequest) -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    with pytest.raises(RiskUnavailable) as raised:
        ask(refuse, risk_request)
    assert raised.value.reason == "unavailable"


def test_a_slow_answer_is_cut_off_at_the_deadline(risk_request: RiskRequest) -> None:
    async def slow(_: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(1)
        return httpx2.Response(200)

    started = asyncio.run(_now())
    with pytest.raises(RiskUnavailable) as raised:
        ask(slow, risk_request, timeout=0.1)
    assert raised.value.reason == "timeout"
    assert asyncio.run(_now()) - started < 0.5


async def _now() -> float:
    return asyncio.get_running_loop().time()


# --- the real decision service, in-process ----------------------------------------------------


def test_the_real_decision_service_reviews_a_big_order_from_a_brand_new_account(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    """The store's request passes PayGuard's strict contract, and its rules see it."""
    sql("UPDATE products SET price_cents = 35000 WHERE id = :id", {"id": LAMP})
    signup(shop)
    add(shop, LAMP, headers=csrf_headers(shop))
    new_order = checkout(shop, save_address(shop)).json()

    payguard = create_payguard(PayGuardSettings())
    payguard.state.redis = Redis.from_url(db_settings.redis_url.rsplit("/", 1)[0] + "/1")
    use(shop, HttpRiskService("http://payguard", 5, transport=httpx2.ASGITransport(app=payguard)))
    assert pay(shop, new_order["id"]).json()["status"] == "paid"  # review proceeds, for now

    [(decision, rules, model, fallback_used, _)] = decisions(sql)
    assert (decision, rules, model, fallback_used) == (
        "review", ["brand_new_account_big_order"], "rules/1", False
    )  # fmt: skip


def test_helpers() -> None:
    assert email_domain_type("a@Gmail.com") == "free"
    assert email_domain_type("a@mailinator.com") == "disposable"
    assert email_domain_type("a@example.com") == "other"
    chrome = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
    assert user_agent_family(chrome) == "Chrome"
    assert user_agent_family(chrome + " Edg/131.0") == "Edge"
    assert user_agent_family("testclient") == "Other"
    assert user_agent_family(None) is None
