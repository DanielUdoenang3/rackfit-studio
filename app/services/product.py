"""
Public product catalogue, read by the shop frontend, plus the variant lookup used by try-on.
"""
from dataclasses import asdict, dataclass
from typing import Optional

from fastapi import status
from sqlalchemy.orm import Session, selectinload

from app.utils.dates import utc
from app.models.product import Product, ProductColourway
from app.utils.cache import Cache, get_or_set
from app.utils.custom_response import error_response, success_response
from app.utils.failures import Failure

# Cache keys. Bump the version when the cached shape changes.
CATALOGUE_CACHE_KEY = "catalogue:list:v2"
CATALOGUE_CACHE_SECONDS = 300            # Admin changes clear these at once anyway
MISSING_CACHE_SECONDS = 60               # "Not found" answers


def _product_cache_key(slug: str) -> str:
    return f"catalogue:product:v2:{slug}"


def _variants_cache_key(slug: str) -> str:
    return f"catalogue:variants:v2:{slug}"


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


async def get_public_products(db: Session, cache: Cache) -> dict:
    async def load():
        return [serialize_product(p) for p in _active_products(db)]

    products = await get_or_set(cache, CATALOGUE_CACHE_KEY, CATALOGUE_CACHE_SECONDS, load)
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Products retrieved successfully.",
        data={"products": products, "total": len(products)},
    )


async def get_public_product(slug: str, db: Session, cache: Cache) -> dict:
    async def load():
        product = (
            db.query(Product)
            .options(selectinload(Product.colourways))
            .filter(Product.slug == slug, Product.is_active.is_(True))
            .first()
        )
        return serialize_product(product) if product else None

    data = await get_or_set(cache, _product_cache_key(slug), CATALOGUE_CACHE_SECONDS, load, MISSING_CACHE_SECONDS)
    if data is None:
        return error_response(status_code=status.HTTP_404_NOT_FOUND, message="Product not found.")
    return success_response(status_code=status.HTTP_200_OK, message="Product retrieved successfully.", data=data)


async def invalidate_catalogue(cache: Cache, *slugs: str) -> None:
    """Clears the cached product list and every cached copy of the given products."""
    keys = [CATALOGUE_CACHE_KEY]
    for slug in slugs:
        if slug:
            keys += [_product_cache_key(slug), _variants_cache_key(slug)]
    await cache.delete(*keys)


# ─── Variant lookup for photo try-on ────────────────────────────────────────────

@dataclass(frozen=True)
class Variant:
    """Everything a try-on needs to know about a product colour, cached as plain data."""
    product_slug: str
    product_name: str
    colour_slug: str
    colour_label: str
    colourway_id: str
    garment_image_url: str
    garment_image_version: Optional[str]

    @property
    def variant_id(self) -> str:
        return f"{self.product_slug}.{self.colour_slug}"

    @property
    def title(self) -> str:
        return f"{self.product_name}, {self.colour_label}"[:120]


async def resolve_variant(db: Session, cache: Cache, variant_id: Optional[str]) -> Variant:
    """
    Finds the product colour for "product.colour" and refuses anything that cannot be tried on.
    The garment picture comes from the database (via the cache), never from request text.
    """
    if not variant_id or variant_id.count(".") != 1:
        raise Failure("PRODUCT_UNAVAILABLE")
    product_slug, colour_slug = variant_id.split(".")
    if not product_slug or not colour_slug or len(variant_id) > 129:
        raise Failure("PRODUCT_UNAVAILABLE")

    async def load():
        product = (
            db.query(Product)
            .options(selectinload(Product.colourways))
            .filter(Product.slug == product_slug)
            .first()
        )
        if product is None:
            return None
        return {
            c.slug: asdict(Variant(
                product_slug=product.slug, product_name=product.name, colour_slug=c.slug,
                colour_label=c.label, colourway_id=c.id, garment_image_url=c.garment_image_url,
                garment_image_version=c.garment_image_version,
            ))
            for c in product.colourways
            if photo_try_on_offered(product, c)
        }

    offered = await get_or_set(cache, _variants_cache_key(product_slug), CATALOGUE_CACHE_SECONDS, load, MISSING_CACHE_SECONDS)
    if not offered or colour_slug not in offered:
        raise Failure("PRODUCT_UNAVAILABLE")
    return Variant(**offered[colour_slug])
