"""Where Spool ships, what it costs, and when flowers can arrive. Defined in code, like the
catalog.

The store is in the US and prices in USD. Shipping is a flat price per shipment by zone: no
weights, carriers or tax (out of scope; production would use a carrier API and Stripe Tax)
(ADR-0010).

**Deliveries** (ADR-0019): an order is split by how its items travel. Flowers go in their own
shipment, delivered by a local florist on a date the customer picks; everything else goes in a
parcel. Each is a shipment at the flat price, so a mixed cart pays shipping twice: two
deliveries really cost more. (E-gift cards travel by email from S4; until then they ride in the
parcel.)

**Flower dates** count from today's date (UTC) on the injected clock, never the wall clock:
the earliest is `flower_lead_days` ahead, moved past a day the country's florists don't
deliver; the latest is FLOWER_DAYS_AHEAD days ahead. The lead time absorbs time-zone
differences, so a date that is open here is open there.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, get_args

CountryCode = Literal[
    "US", "CA", "MX", "GB", "IE", "FR", "DE", "NL", "ES", "IT", "PH", "JP", "SG", "IN", "AU", "BR"
]
Zone = Literal["domestic", "north_america", "europe", "asia_pacific", "latin_america"]

ZONE_SHIPPING_CENTS: dict[Zone, int] = {
    "domestic": 600,
    "north_america": 1400,
    "europe": 1800,
    "asia_pacific": 2200,
    "latin_america": 2200,
}


@dataclass(frozen=True)
class Country:
    code: CountryCode  # ISO 3166-1 alpha-2
    name: str
    zone: Zone
    transit_days: int  # a parcel with the carrier, from the US (fulfillment.py)
    flower_lead_days: int = 1
    flowers_on_sundays: bool = False
    takes_the: bool = False  # "the Philippines", "the United States"

    @property
    def in_sentence(self) -> str:
        """The name as it reads inside a sentence: "Florists in the Philippines"."""
        return f"the {self.name}" if self.takes_the else self.name


# Places long-distance couples plausibly send between. The simulator's personas (S7) draw from
# the same list, so international orders, the normal case here, are common.
# The number is transit_days: rough carrier times from the US.
# Florists: next day in most places, two days where partners need longer; Sundays only where
# florists commonly open on them.
COUNTRIES = (
    Country("US", "United States", "domestic", 3, flowers_on_sundays=True, takes_the=True),
    Country("CA", "Canada", "north_america", 5, flowers_on_sundays=True),
    Country("MX", "Mexico", "north_america", 6),
    Country("GB", "United Kingdom", "europe", 6, takes_the=True),
    Country("IE", "Ireland", "europe", 7),
    Country("FR", "France", "europe", 6),
    Country("DE", "Germany", "europe", 6),
    Country("NL", "Netherlands", "europe", 6, takes_the=True),
    Country("ES", "Spain", "europe", 7),
    Country("IT", "Italy", "europe", 8),
    Country("PH", "Philippines", "asia_pacific", 12, flower_lead_days=2, takes_the=True),
    Country("JP", "Japan", "asia_pacific", 7, flowers_on_sundays=True),
    Country("SG", "Singapore", "asia_pacific", 7, flowers_on_sundays=True),
    Country("IN", "India", "asia_pacific", 10, flower_lead_days=2),
    Country("AU", "Australia", "asia_pacific", 9, flowers_on_sundays=True),
    Country("BR", "Brazil", "latin_america", 14, flower_lead_days=2),
)
COUNTRY_CODES: tuple[str, ...] = get_args(CountryCode)
_BY_CODE: dict[str, Country] = {country.code: country for country in COUNTRIES}


def shipping_cents(country_code: str) -> int:
    """The flat price of one shipment to this country. KeyError for unsupported countries:
    callers validate the country first."""
    return ZONE_SHIPPING_CENTS[_BY_CODE[country_code].zone]


def country(code: str) -> Country:
    return _BY_CODE[code]


FLOWER_DAYS_AHEAD = 60
_SUNDAY = 6  # date.weekday()


@dataclass(frozen=True)
class FlowerWindow:
    """The days flowers can arrive in one country, as of one day."""

    earliest: date
    latest: date
    delivers_on_sundays: bool

    def problem(self, day: date, in_country: str) -> str | None:
        """Why flowers can't arrive on `day`, for the customer, or None if they can.
        `in_country` reads after "in" (Country.in_sentence): "the Philippines"."""
        if day < self.earliest:
            return f"The earliest delivery date is {_long(self.earliest)}."
        if day > self.latest:
            return (
                f"We can deliver up to {FLOWER_DAYS_AHEAD} days ahead, until {_long(self.latest)}."
            )
        if day.weekday() == _SUNDAY and not self.delivers_on_sundays:
            return f"Florists in {in_country} don't deliver on Sundays. Pick another day."
        return None


def flower_window(country_code: str, today: date) -> FlowerWindow:
    rules = _BY_CODE[country_code]
    earliest = today + timedelta(days=rules.flower_lead_days)
    if earliest.weekday() == _SUNDAY and not rules.flowers_on_sundays:
        earliest += timedelta(days=1)
    return FlowerWindow(
        earliest=earliest,
        latest=today + timedelta(days=FLOWER_DAYS_AHEAD),
        delivers_on_sundays=rules.flowers_on_sundays,
    )


def _long(day: date) -> str:
    return f"{day:%A}, {day:%B} {day.day}"
