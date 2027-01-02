"""Every shipment move, allowed and refused. No database: the check is a pure function."""

from itertools import product

import pytest

from store_api.models import SHIPMENT_STATUSES
from store_api.shipments import ALLOWED, IllegalShipmentMove, check_shipment_move

# The design, typed out by hand: built from ALLOWED, it would only compare the table with itself.
MOVES = {
    ("pending", "processing"),
    ("pending", "on_hold"),
    ("pending", "canceled"),
    ("on_hold", "pending"),  # approved: back in line
    ("on_hold", "canceled"),
    ("processing", "shipped"),
    ("processing", "canceled"),
    ("shipped", "delivered"),
}
# Every other pair, staying in place included. From the model's statuses, so a new one is tested.
REFUSED = sorted(set(product(SHIPMENT_STATUSES, repeat=2)) - MOVES)


def test_every_status_has_a_row() -> None:
    assert set(ALLOWED) == set(SHIPMENT_STATUSES)


def test_the_allowed_moves_are_exactly_these() -> None:
    assert {(current, to) for current, targets in ALLOWED.items() for to in targets} == MOVES


@pytest.mark.parametrize(("current", "to"), sorted(MOVES))
def test_an_allowed_move_passes(current: str, to: str) -> None:
    check_shipment_move(current, to)  # raises if refused


@pytest.mark.parametrize(("current", "to"), REFUSED)
def test_any_other_move_is_refused(current: str, to: str) -> None:
    with pytest.raises(IllegalShipmentMove) as refused:
        check_shipment_move(current, to)
    assert (refused.value.current, refused.value.to) == (current, to)


@pytest.mark.parametrize(("current", "to"), [("lost", "delivered"), ("shipped", "lost")])
def test_a_status_that_does_not_exist_is_refused(current: str, to: str) -> None:
    with pytest.raises(IllegalShipmentMove):
        check_shipment_move(current, to)
