"""Where the store gets "now" for anything that describes the data (ADR-0006).

Event times (login events, orders, shipments) come from an injected Clock: the wall clock
normally, the sim clock when the simulator replays months of history in minutes (S7). Session
expiry is not data, so it stays on the database clock (see auth.py).
"""

from datetime import UTC, datetime
from typing import Protocol

from fastapi import Request


class Clock(Protocol):
    def now(self) -> datetime:
        """The current instant, timezone-aware (UTC)."""
        ...


class WallClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def get_clock(request: Request) -> Clock:
    clock: Clock = request.app.state.clock
    return clock
