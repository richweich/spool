"""How a shipment moves: the allowed moves, written out as data, and one check that refuses
anything else, including staying in place (callers look first, as with `orders.settle`).

Pure: no database and no clock. The worker decides *when* a shipment moves; this only says
whether it may. Parcels and flowers take the same path: for flowers, "shipped" means the
florist's van has left. A box can be canceled until it ships; money for a lost one is a refund
on the order, not a shipment status.
"""

# From each status (models.SHIPMENT_STATUSES), where a shipment can go next.
ALLOWED: dict[str, frozenset[str]] = {
    "pending": frozenset({"processing", "on_hold", "canceled"}),
    # The review (S6) approves (back in line: pending, due now) or rejects.
    "on_hold": frozenset({"pending", "canceled"}),
    "processing": frozenset({"shipped", "canceled"}),
    "shipped": frozenset({"delivered"}),
    "delivered": frozenset(),
    "canceled": frozenset(),
}


class IllegalShipmentMove(Exception):
    def __init__(self, current: str, to: str) -> None:
        super().__init__(f"shipment move {current} -> {to} is not allowed")
        self.current = current
        self.to = to


def check_shipment_move(current: str, to: str) -> None:
    """Raise IllegalShipmentMove unless a shipment in `current` may move to `to`. A status that
    doesn't exist is refused like any other move that isn't in the table."""
    if to not in ALLOWED.get(current, frozenset()):
        raise IllegalShipmentMove(current, to)
