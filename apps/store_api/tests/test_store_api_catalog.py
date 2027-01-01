"""Catalog seed and endpoints against real Postgres."""

import asyncio

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

from store_api.catalog import CATEGORIES, PRODUCTS
from store_api.db import create_sessionmaker
from store_api.seed import seed_catalog
from store_api.settings import Settings

pytestmark = pytest.mark.integration


def seed(settings: Settings) -> None:
    async def run() -> None:
        engine = create_async_engine(settings.database_url())
        try:
            async with create_sessionmaker(engine, settings)() as db:
                await seed_catalog(db)
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.fixture
def seeded(client: TestClient, clean_state: Settings) -> TestClient:
    seed(clean_state)
    return client


def test_catalog_matches_the_storefront_spec() -> None:
    assert len(CATEGORIES) == 6
    assert 20 <= len(PRODUCTS) <= 30  # "about 25 products"
    assert {p.category for p in PRODUCTS} == {c.slug for c in CATEGORIES}
    assert len({p.slug for p in PRODUCTS}) == len(PRODUCTS)


def test_seeding_twice_changes_nothing(clean_state: Settings, sql: Sql) -> None:
    seed(clean_state)
    first = sql("SELECT id, slug, price_cents FROM products ORDER BY slug")
    seed(clean_state)
    assert sql("SELECT id, slug, price_cents FROM products ORDER BY slug") == first
    assert len(first) == len(PRODUCTS)


def test_seed_updates_changed_products_and_deactivates_removed_ones(
    clean_state: Settings, sql: Sql
) -> None:
    sql(
        "INSERT INTO products (slug, title, description, category, price_cents, fulfillment, image)"
        " VALUES ('discontinued-mug', 'Mug', 'Old', 'keepsakes', 1500, 'ship', '/x.svg')"
    )
    seed(clean_state)
    sql("UPDATE products SET price_cents = 1 WHERE slug = 'voice-bear'")
    seed(clean_state)
    assert sql("SELECT active FROM products WHERE slug = 'discontinued-mug'") == [(False,)]
    assert sql("SELECT price_cents FROM products WHERE slug = 'voice-bear'") == [(4200,)]


def test_categories_are_listed_in_order(client: TestClient) -> None:
    response = client.get("/api/categories")
    assert response.status_code == 200
    assert [c["slug"] for c in response.json()] == [c.slug for c in CATEGORIES]


def test_products_by_category_cheapest_first(seeded: TestClient) -> None:
    lamps = seeded.get("/api/products", params={"category": "distance-lamps"}).json()
    assert [p["slug"] for p in lamps] == [
        "glow-cubes",
        "classic-touch-lamps",
        "lumen-lamps",
        "moonlight-orbs",
    ]
    assert all(p["is_pair"] for p in lamps)
    assert "description" not in lamps[0]  # summaries only in lists


def test_all_products_without_a_category(seeded: TestClient) -> None:
    assert len(seeded.get("/api/products").json()) == len(PRODUCTS)


def test_unknown_category_is_a_validation_error(seeded: TestClient) -> None:
    response = seeded.get("/api/products", params={"category": "weapons"})
    assert response.status_code == 422
    assert response.json()["error"]["fields"][0]["field"] == "query.category"


def test_product_detail(seeded: TestClient) -> None:
    response = seeded.get("/api/products/sunday-peonies")
    assert response.status_code == 200
    body = response.json()
    assert body["fulfillment"] == "flowers"
    assert body["price_cents"] == 6800
    assert body["image"] == "/catalog/flowers.svg"


def test_unknown_and_inactive_products_are_404(seeded: TestClient, sql: Sql) -> None:
    assert seeded.get("/api/products/nope").json()["error"]["code"] == "product_not_found"
    sql("UPDATE products SET active = false WHERE slug = 'voice-cat'")
    assert seeded.get("/api/products/voice-cat").status_code == 404
    assert "voice-cat" not in {p["slug"] for p in seeded.get("/api/products").json()}


def test_database_rejects_unknown_category_and_free_products(seeded: TestClient, sql: Sql) -> None:
    for statement in (
        "UPDATE products SET category = 'weapons' WHERE slug = 'voice-bear'",
        "UPDATE products SET price_cents = 0 WHERE slug = 'voice-bear'",
    ):
        with pytest.raises(Exception, match="check constraint"):
            sql(statement)
