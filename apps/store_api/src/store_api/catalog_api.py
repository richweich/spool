"""Public catalog endpoints: categories, products by category, one product. No login needed."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.catalog import CATEGORIES, CategorySlug, Fulfillment, Personalization
from store_api.db import get_db
from store_api.errors import ApiError, ErrorResponse
from store_api.models import Product

router = APIRouter(prefix="/api", tags=["catalog"])
Db = Annotated[AsyncSession, Depends(get_db)]


class CategoryOut(BaseModel):
    slug: CategorySlug
    title: str
    blurb: str


class ProductSummary(BaseModel):
    id: uuid.UUID
    slug: str
    title: str
    category: CategorySlug
    price_cents: int
    is_pair: bool
    personalization: Personalization
    image: str
    # How it travels: a parcel, a florist on a chosen date, or email. Checkout splits on it.
    fulfillment: Fulfillment


class ProductDetail(ProductSummary):
    description: str


@router.get("/categories")
async def categories() -> list[CategoryOut]:
    return [CategoryOut(slug=c.slug, title=c.title, blurb=c.blurb) for c in CATEGORIES]


@router.get("/products")
async def products(
    db: Db, category: Annotated[CategorySlug | None, Query()] = None
) -> list[ProductSummary]:
    """Active products, cheapest first; one category, or all of them."""
    query = select(Product).where(Product.active).order_by(Product.price_cents, Product.slug)
    if category is not None:
        query = query.where(Product.category == category)
    rows = (await db.scalars(query)).all()
    return [ProductSummary.model_validate(row, from_attributes=True) for row in rows]


@router.get("/products/{slug}", responses={404: {"model": ErrorResponse}})
async def product(slug: str, db: Db) -> ProductDetail:
    row = await db.scalar(select(Product).where(Product.slug == slug, Product.active))
    if row is None:
        raise ApiError(404, "product_not_found", "We couldn't find that product.")
    return ProductDetail.model_validate(row, from_attributes=True)
