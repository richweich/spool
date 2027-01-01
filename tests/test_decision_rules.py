"""The v0 rules on plain values: each rule at its threshold, and how hits combine."""

import pytest
from pydantic import ValidationError
from risk_requests import make_request

from payguard.common.risk import RiskRequest
from payguard.serving import rules
from payguard.serving.rules import History, evaluate


def test_nothing_suspicious_is_allowed() -> None:
    verdict = evaluate(make_request(), History(card_attempts_1h=1, users_per_card_24h=1))
    assert verdict.decision == "allow"
    assert verdict.rules_fired == []


@pytest.mark.parametrize(
    ("history", "fires"),
    [
        (History(cards_per_device_1h=rules.CARD_TESTING_CARDS_PER_DEVICE_1H - 1), False),
        (History(cards_per_device_1h=rules.CARD_TESTING_CARDS_PER_DEVICE_1H), True),
    ],
)
def test_card_testing_blocks_at_its_threshold(history: History, fires: bool) -> None:
    verdict = evaluate(make_request(), history)
    assert ("card_testing" in verdict.rules_fired) is fires
    assert verdict.decision == ("block" if fires else "allow")


def test_a_shared_card_goes_to_review() -> None:
    verdict = evaluate(make_request(), History(users_per_card_24h=rules.SHARED_CARD_USERS_24H))
    assert verdict.decision == "review"
    assert verdict.reasons[0].detail == "This card was used by 3 accounts in the last 24 hours"


def test_card_velocity_goes_to_review() -> None:
    verdict = evaluate(make_request(), History(card_attempts_1h=rules.CARD_ATTEMPTS_1H))
    assert verdict.rules_fired == ["card_velocity"]


def test_gift_cards_from_a_new_account_go_to_review_an_old_account_passes() -> None:
    over = History(gift_card_cents_by_user_24h=rules.NEW_ACCOUNT_GIFT_CARD_CENTS_24H + 1)
    new = evaluate(make_request(account_age_days=2), over)
    old = evaluate(make_request(account_age_days=rules.NEW_ACCOUNT_DAYS), over)
    assert new.rules_fired == ["new_account_gift_cards"]
    assert "$100.01 in gift cards in 24 hours from an account 2.0 days old" in new.reasons[0].detail
    assert old.decision == "allow"


def test_gift_cards_over_the_limit_go_to_review_for_anyone() -> None:
    history = History(gift_card_cents_by_user_24h=rules.GIFT_CARD_CENTS_24H + 1)
    assert evaluate(make_request(account_age_days=900), history).rules_fired == ["gift_card_limit"]


def test_a_big_order_from_a_brand_new_account_goes_to_review() -> None:
    big = rules.BRAND_NEW_ACCOUNT_CARD_CENTS

    def fired(age_days: float, cents: int) -> list[str]:
        request = make_request(account_age_days=age_days, card_amount_cents=cents)
        return evaluate(request, History()).rules_fired

    assert fired(0.1, big) == ["brand_new_account_big_order"]
    assert fired(0.1, big - 1) == []
    assert fired(1, big) == []


def test_the_most_severe_hit_wins_and_every_reason_is_kept() -> None:
    history = History(
        blocklisted=frozenset({"device", "card"}),
        users_per_card_24h=rules.SHARED_CARD_USERS_24H,
    )
    verdict = evaluate(make_request(), history)
    assert verdict.decision == "block"
    assert verdict.rules_fired == ["blocklist", "shared_card"]
    assert verdict.reasons[0].detail == "On the blocklist: card, device"


def test_the_contract_refuses_unknown_fields_and_raw_identifiers() -> None:
    body = make_request().model_dump(mode="json")
    with pytest.raises(ValidationError):
        RiskRequest.model_validate({**body, "surprise": 1})
    body["user"]["id_hash"] = "someone@example.com"
    with pytest.raises(ValidationError):
        RiskRequest.model_validate(body)
