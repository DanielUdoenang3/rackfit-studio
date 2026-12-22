"""
Public product catalogue, read by the shop frontend, plus the variant lookup used by try-on.
"""
import json
from typing import Optional, Tuple

from fastapi import status
from sqlalchemy.orm import Session, selectinload

from app.utils.dates import utc
from app.models.product import Product, ProductColourway
from app.utils.cache import Cache
from app.utils.custom_response import error_response, success_response
from app.utils.failures import Failure

CATALOGUE_CACHE_KEY = "catalogue:public:v1"
CATALOGUE_CACHE_SECONDS = 300


def serialize_colourway(colourway: ProductColourway, product: Product, admin: bool = False) -> dict:
    data = {
        "id": colourway.slug,
        "variant_id": f"{product.slug}.{colourway.slug}",
        "label": colourway.label,
        "hex_code": colourway.hex_code,
        "available": colourway.available,
        "garment_image_url": colourway.garment_image_url,
        "sort_order": colourway.sort_order,
    }
    if admin:
        data["uuid"] = colourway.id
        data["created_at"] = utc(colourway.created_at)
        data["updated_at"] = utc(colourway.updated_at)
    return data


def photo_try_on_offered(product: Product, colourway: Optional[ProductColourway] = None) -> bool:
    if not product.is_active or "photo" not in (product.modes or []):
        return False
    if colourway is None:
        return any(c.available and c.garment_image_url for c in product.colourways)
    return bool(colourway.available and colourway.garment_image_url)


def serialize_product(product: Product, admin: bool = False) -> dict:
    colourways = product.colourways if admin else [c for c in product.colourways]
    data = {
        "id": product.slug,
        "name": product.name,
        "description": product.description,
        "category": product.category,
        "price": float(product.price) if product.price is not None else None,
        "currency": product.currency,
        "sizes": product.sizes or [],
        "modes": product.modes or [],
        "photo_try_on": photo_try_on_offered(product),
        "colourways": [serialize_colourway(c, product, admin) for c in colourways],
    }
    if admin:
        data["uuid"] = product.id
        data["is_active"] = product.is_active
        data["sort_order"] = product.sort_order
        data["created_at"] = utc(product.created_at)
        data["updated_at"] = utc(product.updated_at)
    return data


def _active_products(db: Session):
    return (
        db.query(Product)
        .options(selectinload(Product.colourways))
        .filter(Product.is_active.is_(True))
        .order_by(Product.sort_order, Product.name)
        .all()
    )


async def get_public_products(db: Session, cache: Cache):
    cached = await cache.get(CATALOGUE_CACHE_KEY)
    if cached:
        products = json.loads(cached)
    else:
        products = [serialize_product(p) for p in _active_products(db)]
        await cache.set(CATALOGUE_CACHE_KEY, json.dumps(products), CATALOGUE_CACHE_SECONDS)

    return success_response(
        status_code=status.HTTP_200_OK,
        message="Products retrieved successfully.",
        data={"products": products, "total": len(products)},
    )


def _product_cache_key(slug: str) -> str:
    return f"catalogue:product:v1:{slug}"


async def get_public_product(slug: str, db: Session, cache: Cache):
    key = _product_cache_key(slug)
    cached = await cache.get(key)
    if cached:
        data = json.loads(cached)
    else:
        product = (
            db.query(Product)
            .options(selectinload(Product.colourways))
            .filter(Product.slug == slug, Product.is_active.is_(True))
            .first()
        )
        if product is None:
            return error_response(status_code=status.HTTP_404_NOT_FOUND, message="Product not found.")
        data = serialize_product(product)
        await cache.set(key, json.dumps(data), CATALOGUE_CACHE_SECONDS)

    return success_response(status_code=status.HTTP_200_OK, message="Product retrieved successfully.", data=data)


async def invalidate_catalogue(cache: Cache, *slugs: str) -> None:
    """Clears the cached product list and the cached copies of the given products."""
    await cache.delete(CATALOGUE_CACHE_KEY, *(_product_cache_key(slug) for slug in slugs if slug))


def resolve_variant(db: Session, variant_id: Optional[str]) -> Tuple[Product, ProductColourway]:
    """
    Finds the product and colourway for "product.colour". Refuses anything that cannot be
    tried on. The garment picture is found from the database, never from request text.
    """
    if not variant_id or variant_id.count(".") != 1:
        raise Failure("PRODUCT_UNAVAILABLE")
    product_slug, colour_slug = variant_id.split(".")
    colourway = (
        db.query(ProductColourway)
        .join(Product)
        .options(selectinload(ProductColourway.product))
        .filter(Product.slug == product_slug, ProductColourway.slug == colour_slug)
        .first()
    )
    if colourway is None or not photo_try_on_offered(colourway.product, colourway):
        raise Failure("PRODUCT_UNAVAILABLE")
    return colourway.product, colourway
