"""Where Spool ships and what it costs (ADR-0010). Defined in code, like the catalog.

The store is in the US and prices in USD. Shipping is a flat price per shipment by zone: no
weights, carriers or tax (out of scope; production would use a carrier API and Stripe Tax).
"""

from dataclasses import dataclass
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


# Places long-distance couples plausibly send between. The simulator's personas (S7) draw from
# the same list, so international orders, the normal case here, are common.
COUNTRIES = (
    Country("US", "United States", "domestic"),
    Country("CA", "Canada", "north_america"),
    Country("MX", "Mexico", "north_america"),
    Country("GB", "United Kingdom", "europe"),
    Country("IE", "Ireland", "europe"),
    Country("FR", "France", "europe"),
    Country("DE", "Germany", "europe"),
    Country("NL", "Netherlands", "europe"),
    Country("ES", "Spain", "europe"),
    Country("IT", "Italy", "europe"),
    Country("PH", "Philippines", "asia_pacific"),
    Country("JP", "Japan", "asia_pacific"),
    Country("SG", "Singapore", "asia_pacific"),
    Country("IN", "India", "asia_pacific"),
    Country("AU", "Australia", "asia_pacific"),
    Country("BR", "Brazil", "latin_america"),
)
COUNTRY_CODES: tuple[str, ...] = get_args(CountryCode)
_BY_CODE: dict[str, Country] = {country.code: country for country in COUNTRIES}


def shipping_cents(country_code: str) -> int:
    """The flat price of one shipment to this country. KeyError for unsupported countries:
    callers validate the country first."""
    return ZONE_SHIPPING_CENTS[_BY_CODE[country_code].zone]
