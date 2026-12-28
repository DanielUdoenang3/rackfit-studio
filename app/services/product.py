"""
Public product catalogue, read by the shop, plus the variant lookup used by photo try-on.

Products are served in exactly the shape of the frontend's zod productSchema
(src/domain/catalog/schema.ts): camelCase, and optional fields are left out rather than sent as
null (zod's .optional() refuses null). The shop can run productSchema.parse() on what it gets.
"""
from dataclasses import asdict, dataclass
from typing import Optional

from fastapi import status
from sqlalchemy.orm import Session, selectinload

from app.models.product import CATEGORIES, Product, ProductColourway
from app.utils.cache import Cache, get_or_set
from app.utils.custom_response import error_response, success_response
from app.utils.dates import utc
from app.utils.failures import Failure

# Cache keys. Bump the version when the cached shape changes.
CATALOGUE_CACHE_SECONDS = 300            # Admin changes clear these at once anyway
MISSING_CACHE_SECONDS = 60               # "Not found" answers


def _list_cache_key(category: Optional[str]) -> str:
    return f"catalogue:list:v5:{category or 'all'}"


def _product_cache_key(slug: str) -> str:
    return f"catalogue:product:v5:{slug}"


def _variants_cache_key(slug: str) -> str:
    return f"catalogue:variants:v5:{slug}"


# ─── Serialising ────────────────────────────────────────────────────────────────

def _drop_none(data: dict) -> dict:
    return {k: v for k, v in data.items() if v is not None}


def serialize_colourway(colourway: ProductColourway, admin: bool = False) -> dict:
    data = {
        "id": colourway.slug,
        "label": colourway.label,
        "hex": colourway.hex,
        "trimHex": colourway.trim_hex,
        "available": colourway.available,
        # True exactly when the shop has a garment picture for photo try-on in this colour.
        "photo": bool(colourway.garment_image_url),
    }
    if colourway.picture_url:
        data["picture"] = colourway.picture_url
    if admin:
        data.update({
            "uuid": colourway.id,
            "variantId": colourway.variant_id,
            "garmentImageUrl": colourway.garment_image_url,
            "sortOrder": colourway.sort_order,
            "createdAt": utc(colourway.created_at),
            "updatedAt": utc(colourway.updated_at),
        })
    return data


def _size(spec: dict) -> dict:
    out = {
        "id": spec["id"],
        "label": spec["label"],
        "system": spec["system"],
        "garment": _drop_none(spec.get("garment") or {}),
        "provenance": spec["provenance"],
        "available": spec.get("available", True),
    }
    for name in ("footLengthMm", "footWidthMm"):
        if spec.get(name) is not None:
            out[name] = spec[name]
    return out


def stock_map(product: Product) -> dict:
    """{colour: {size: how many are left}} for every colour and size on sale. No row means none."""
    size_ids = [s["id"] for s in product.sizes or []]
    stock = {}
    for colourway in product.colourways:
        left = {item.size_id: item.quantity for item in colourway.stock_items}
        stock[colourway.slug] = {size_id: left.get(size_id, 0) for size_id in size_ids}
    return stock


def _finer_sizing(product: Product) -> dict:
    """What is empty is left out: the shop then says that nobody has told it."""
    return {name: value for name, value in {
        "tolerance": product.tolerance,
        "stretchPercent": _drop_none(product.stretch_percent or {}),
        "toeShape": product.toe_shape,
        "brand": product.brand and {"id": product.brand.id, "name": product.brand.name},
    }.items() if value}


def serialize_product(product: Product, admin: bool = False) -> dict:
    asset = product.asset or {}
    data = {
        "id": product.slug,
        "name": product.name,
        "category": product.category,
        "summary": product.summary,
        "material": product.material,
        "stretch": product.stretch,  # Null is meaningful here: the seller has not said
        "price": {
            "amount": float(product.price_amount),
            "currency": product.currency,
            "placeholder": product.price_placeholder,
        },
        "hero": product.hero,
        "fresh": product.fresh,
        "modes": list(product.modes or []),
        "colorways": [serialize_colourway(c, admin) for c in product.colourways],
        "sizes": [_size(s) for s in product.sizes or []],
        "defaultSizeId": product.default_size_id,
        "easeBands": product.ease_bands or {},
        "asset": {
            "kind": asset.get("kind"),
            "finish": asset.get("finish"),
            "version": asset.get("version"),
            "coversFootCm": asset.get("coversFootCm", 0),
            "fittedSizeIds": asset.get("fittedSizeIds", []),
        },
        "rights": product.rights or {},
        # Not part of the frontend's productSchema yet, which ignores keys it does not know.
        "stock": stock_map(product),
    }
    data.update(_finer_sizing(product))
    if product.compare_size_ids:
        data["compareSizeIds"] = list(product.compare_size_ids)
    if admin:
        data.update({
            "uuid": product.id,
            "isActive": product.is_active,
            "sortOrder": product.sort_order,
            "createdAt": utc(product.created_at),
            "updatedAt": utc(product.updated_at),
        })
    return data


def photo_try_on_offered(product: Product, colourway: ProductColourway) -> bool:
    return bool(
        product.is_active
        and "photo" in (product.modes or [])
        and colourway.available
        and colourway.garment_image_url
    )


# ─── Public reads ───────────────────────────────────────────────────────────────

def with_colours_and_stock():
    return selectinload(Product.colourways).selectinload(ProductColourway.stock_items)


def _active_products(db: Session, category: Optional[str]):
    query = db.query(Product).options(with_colours_and_stock()).filter(Product.is_active.is_(True))
    if category:
        query = query.filter(Product.category == category)
    return query.order_by(Product.sort_order, Product.name).all()


async def get_public_products(db: Session, cache: Cache, category: Optional[str] = None) -> dict:
    if category is not None and category not in CATEGORIES:
        return error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            message=f"category must be one of: {', '.join(CATEGORIES)}.",
        )

    async def load():
        return [serialize_product(p) for p in _active_products(db, category)]

    products = await get_or_set(cache, _list_cache_key(category), CATALOGUE_CACHE_SECONDS, load)
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Products retrieved successfully.",
        data={"products": products, "total": len(products)},
    )


async def get_public_product(slug: str, db: Session, cache: Cache) -> dict:
    async def load():
        product = (
            db.query(Product)
            .options(with_colours_and_stock())
            .filter(Product.slug == slug, Product.is_active.is_(True))
            .first()
        )
        return serialize_product(product) if product else None

    data = await get_or_set(cache, _product_cache_key(slug), CATALOGUE_CACHE_SECONDS, load, MISSING_CACHE_SECONDS)
    if data is None:
        return error_response(status_code=status.HTTP_404_NOT_FOUND, message="Product not found.")
    return success_response(status_code=status.HTTP_200_OK, message="Product retrieved successfully.", data=data)


async def invalidate_catalogue(cache: Cache, *slugs: str) -> None:
    """Clears every cached product list and every cached copy of the given products."""
    keys = [_list_cache_key(None)] + [_list_cache_key(c) for c in CATEGORIES]
    for slug in slugs:
        if slug:
            keys += [_product_cache_key(slug), _variants_cache_key(slug)]
    await cache.delete(*keys)


# ─── Variant lookup for photo try-on ────────────────────────────────────────────

DESIGN_PREFIX = "design."  # "design.<id>" is a shopper's design, not a product (see services/try_on.py)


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
