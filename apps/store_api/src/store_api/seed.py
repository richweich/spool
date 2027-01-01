"""`store-api-seed`: make the products table match catalog.PRODUCTS and add the promo codes.
Safe to re-run.

Upserts every product by slug and deactivates products that are no longer in the list (never
deletes: order items reference them). Runs after migrations, as a one-shot job like
store-api-migrate.
"""

import asyncio
from dataclasses import dataclass

import structlog
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common.logging import configure_logging
from store_api.catalog import PRODUCTS
from store_api.db import create_engine, create_sessionmaker
from store_api.models import Product, PromoCode
from store_api.settings import Settings

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class SeedPromo:
    code: str
    percent_off: int
    max_uses: int | None


# The simulator's shoppers use these; fraud rings share the generous one (S7).
PROMO_CODES = (
    SeedPromo("WELCOME10", 10, None),
    SeedPromo("MILES15", 15, 1000),
    SeedPromo("ANNIVERSARY25", 25, 100),
)


async def seed_catalog(db: AsyncSession) -> None:
    rows = [
        {
            "slug": product.slug,
            "title": product.title,
            "description": product.description,
            "category": product.category,
            "price_cents": product.price_cents,
            "is_pair": product.is_pair,
            "personalization": product.personalization,
            "fulfillment": product.fulfillment,
            "image": product.image,
            "active": True,
        }
        for product in PRODUCTS
    ]
    statement = insert(Product).values(rows)
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[Product.slug],
            set_={column: statement.excluded[column] for column in rows[0] if column != "slug"},
        )
    )
    await db.execute(
        update(Product)
        .where(Product.slug.not_in([product.slug for product in PRODUCTS]), Product.active)
        .values(active=False)
    )
    await db.commit()


async def seed_promo_codes(db: AsyncSession) -> None:
    """Upsert the codes' terms. `used` is never touched: it counts real orders."""
    statement = insert(PromoCode).values(
        [
            {"code": p.code, "percent_off": p.percent_off, "max_uses": p.max_uses}
            for p in PROMO_CODES
        ]
    )
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[PromoCode.code],
            set_={
                "percent_off": statement.excluded.percent_off,
                "max_uses": statement.excluded.max_uses,
            },
        )
    )
    await db.commit()


async def _main(settings: Settings) -> None:
    engine = create_engine(settings)
    try:
        async with create_sessionmaker(engine, settings)() as db:
            await seed_catalog(db)
            await seed_promo_codes(db)
    finally:
        await engine.dispose()
    log.info("catalog_seeded", products=len(PRODUCTS), promo_codes=len(PROMO_CODES))


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]  # required fields come from the environment
    configure_logging(settings.log_level)
    asyncio.run(_main(settings))
