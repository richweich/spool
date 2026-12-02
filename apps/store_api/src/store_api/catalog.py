"""The catalog: six fixed categories and the seeded products (STOREFRONT.md §1).

Categories are part of the product design (each has its own fulfillment and fraud profile), so
they live in code, and a CHECK on products.category keeps the database in line. Products are
content: `store-api-seed` upserts them by slug, so editing this file and re-running the seed is
how the catalog changes. A product removed from this list is deactivated, never deleted, because
order items will reference it.
"""

from dataclasses import dataclass
from typing import Literal

CategorySlug = Literal[
    "keepsakes", "voice-plushies", "distance-lamps", "flowers", "care-packages", "gift-cards"
]
Personalization = Literal["none", "engraving", "voice"]
Fulfillment = Literal["ship", "flowers", "digital"]


@dataclass(frozen=True)
class Category:
    slug: CategorySlug
    title: str
    blurb: str


CATEGORIES: tuple[Category, ...] = (
    Category("keepsakes", "Keepsakes", "Small things that stay with them, engraved if you like."),
    Category("voice-plushies", "Voice plushies", "Something soft that says it in your voice."),
    Category("distance-lamps", "Distance lamps", "Touch yours and theirs lights up, wherever."),
    Category("flowers", "Flowers", "Fresh bouquets and plants, delivered on the day you pick."),
    Category("care-packages", "Care packages", "A box of comfort for the long weeks apart."),
    Category("gift-cards", "E-gift cards", "Let them choose. Emailed instantly."),
)
CATEGORY_SLUGS: tuple[str, ...] = tuple(category.slug for category in CATEGORIES)


@dataclass(frozen=True)
class SeedProduct:
    slug: str
    title: str
    category: CategorySlug
    price_cents: int
    description: str
    personalization: Personalization = "none"
    is_pair: bool = False

    @property
    def fulfillment(self) -> Fulfillment:
        if self.category == "gift-cards":
            return "digital"
        if self.category == "flowers":
            return "flowers"
        return "ship"

    @property
    def image(self) -> str:
        # One illustration per category for now (served by the web app); real photos replace
        # this per product later without a schema change.
        return f"/catalog/{self.category}.svg"


def _gift_card(dollars: int) -> SeedProduct:
    return SeedProduct(
        slug=f"gift-card-{dollars}",
        title=f"${dollars} e-gift card",
        category="gift-cards",
        price_cents=dollars * 100,
        description="A Spool gift card, emailed to them with your message. Never expires.",
    )


PRODUCTS: tuple[SeedProduct, ...] = (
    # Keepsakes: $15-$90, shipped, low fraud risk (personalized, hard to resell).
    SeedProduct(
        "moon-and-star-keychains",
        "Moon & star keychains",
        "keepsakes",
        2800,
        "A brass moon for you, a star for them. Each engraved with a date that matters.",
        personalization="engraving",
        is_pair=True,
    ),
    SeedProduct(
        "coordinates-bracelet",
        "Coordinates bracelet",
        "keepsakes",
        6400,
        "A slim sterling bracelet engraved with the coordinates of their city.",
        personalization="engraving",
    ),
    SeedProduct(
        "open-when-letters",
        "Open-when letter set",
        "keepsakes",
        2200,
        "Twelve sealed envelopes: open when you miss me, when you can't sleep, when it's raining.",
    ),
    SeedProduct(
        "two-cities-print",
        "Two cities print",
        "keepsakes",
        4500,
        "Both of your cities on one map, joined by a single red thread.",
        personalization="engraving",
    ),
    SeedProduct(
        "shared-sky-star-map",
        "Shared sky star map",
        "keepsakes",
        8800,
        "The night sky over both of you on the same date, framed in oak.",
    ),
    # Voice plushies: $30-$55, shipped, recorded message.
    SeedProduct(
        "voice-bear",
        "Voice bear",
        "voice-plushies",
        4200,
        "Squeeze his paw to hear your message. Up to 30 seconds, recorded right here.",
        personalization="voice",
    ),
    SeedProduct(
        "voice-otter",
        "Voice otter",
        "voice-plushies",
        3800,
        "Otters hold hands so they don't drift apart. This one holds your voice.",
        personalization="voice",
    ),
    SeedProduct(
        "voice-capybara",
        "Voice capybara",
        "voice-plushies",
        4800,
        "The calmest creature alive, now saying goodnight in your voice.",
        personalization="voice",
    ),
    SeedProduct(
        "voice-cat",
        "Voice cat",
        "voice-plushies",
        3400,
        "A sleepy tabby with your message tucked inside.",
        personalization="voice",
    ),
    # Distance lamps: $120-$220, shipped, high fraud risk (expensive, resellable).
    SeedProduct(
        "glow-cubes",
        "Glow cubes",
        "distance-lamps",
        12000,
        "Two small wooden cubes. Tap yours and theirs glows, anywhere with Wi-Fi.",
        is_pair=True,
    ),
    SeedProduct(
        "classic-touch-lamps",
        "Classic touch lamps",
        "distance-lamps",
        13900,
        "The original pair: touch to send a color, see it glow on their side.",
        is_pair=True,
    ),
    SeedProduct(
        "lumen-lamps",
        "Lumen lamps",
        "distance-lamps",
        17900,
        "Linen shades and a warmer light, for bedside tables in two time zones.",
        is_pair=True,
    ),
    SeedProduct(
        "moonlight-orbs",
        "Moonlight orbs",
        "distance-lamps",
        21900,
        "Hand-blown glass moons that brighten slowly when the other one is touched.",
        is_pair=True,
    ),
    # Flowers: $45-$140, local partner delivery on a chosen date, medium risk.
    SeedProduct(
        "letterbox-wildflowers",
        "Letterbox wildflowers",
        "flowers",
        4500,
        "A slim box of seasonal wildflowers that fits through the door.",
    ),
    SeedProduct(
        "sunday-peonies",
        "Sunday peonies",
        "flowers",
        6800,
        "A loose armful of peonies, delivered on the day you choose.",
    ),
    SeedProduct(
        "golden-hour-roses",
        "Golden hour roses",
        "flowers",
        9500,
        "Two dozen amber roses, the color of a long evening call.",
    ),
    SeedProduct(
        "potted-olive-tree",
        "Potted olive tree",
        "flowers",
        14000,
        "A small olive tree in a terracotta pot. It outlasts the distance.",
    ),
    # Care packages: $35-$80, shipped, medium risk.
    SeedProduct(
        "exam-week-fuel",
        "Exam week fuel",
        "care-packages",
        3500,
        "Good coffee, dark chocolate and a note that says you've got this.",
    ),
    SeedProduct(
        "sick-day-comfort",
        "Sick day comfort",
        "care-packages",
        3800,
        "Tea, honey, soft socks and a book for the couch.",
    ),
    SeedProduct(
        "movie-night-in",
        "Movie night in",
        "care-packages",
        4500,
        "Popcorn, candy and two matching mugs for watching the same film at once.",
    ),
    SeedProduct(
        "taste-of-home",
        "Taste of home",
        "care-packages",
        8000,
        "Snacks from your city to theirs, so home feels a little closer.",
    ),
    # E-gift cards: $10-$200, digital and instant, the top target for stolen cards.
    *(_gift_card(dollars) for dollars in (10, 25, 50, 100, 200)),
)
