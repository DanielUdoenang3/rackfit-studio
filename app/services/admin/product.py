"""
Admin product management: products, their colourways, and garment pictures on Cloudinary.

Every change clears the public catalogue cache so the shop sees it at once.
"""
import asyncio
from typing import Optional

from fastapi import UploadFile, status
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

from app.models.product import Product, ProductColourway
from app.schema.product import ColourwayCreate, ColourwayUpdate, ProductCreate, ProductUpdate
from app.services.photo import MAX_GARMENT_BYTES, check_garment_upload
from app.services.product import invalidate_catalogue, serialize_colourway, serialize_product
from app.utils import cloudinary as storage
from app.utils.cache import Cache
from app.utils.custom_response import error_response, success_response


# ─── Lookups ────────────────────────────────────────────────────────────────────

def _find_product(db: Session, product_id: str) -> Product:
    """Accepts the product's slug (e.g. halo-bomber) or its internal uuid."""
    product = (
        db.query(Product)
        .options(selectinload(Product.colourways))
        .filter(or_(Product.slug == product_id, Product.id == product_id))
        .first()
    )
    if product is None:
        error_response(status_code=status.HTTP_404_NOT_FOUND, message="Product not found.")
    return product


def _find_colourway(product: Product, colourway_id: str) -> ProductColourway:
    for colourway in product.colourways:
        if colourway.slug == colourway_id or colourway.id == colourway_id:
            return colourway
    error_response(status_code=status.HTTP_404_NOT_FOUND, message="Colourway not found.")


def _ensure_unique_slug(db: Session, slug: str, exclude_id: Optional[str] = None) -> None:
    query = db.query(Product).filter(Product.slug == slug)
    if exclude_id:
        query = query.filter(Product.id != exclude_id)
    if query.first():
        error_response(status_code=status.HTTP_409_CONFLICT, message=f"A product with id '{slug}' already exists.")


def _product_payload(product: Product, message: str, status_code: int = status.HTTP_200_OK):
    return success_response(status_code=status_code, message=message, data=serialize_product(product, admin=True))


# ─── Products ───────────────────────────────────────────────────────────────────

async def list_products(
    db: Session, page: int = 1, page_size: int = 20, search: Optional[str] = None, is_active: Optional[bool] = None
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    query = db.query(Product).options(selectinload(Product.colourways))
    if search:
        pattern = f"%{search.strip()}%"
        query = query.filter(or_(Product.name.ilike(pattern), Product.slug.ilike(pattern), Product.category.ilike(pattern)))
    if is_active is not None:
        query = query.filter(Product.is_active.is_(is_active))

    total = query.count()
    products = query.order_by(Product.sort_order, Product.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Products retrieved successfully.",
        data={
            "products": [serialize_product(p, admin=True) for p in products],
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": (total + page_size - 1) // page_size,
            },
        },
    )


async def create_product(data: ProductCreate, db: Session, cache: Cache):
    _ensure_unique_slug(db, data.id)
    colour_slugs = [c.id for c in data.colourways]
    if len(colour_slugs) != len(set(colour_slugs)):
        return error_response(status_code=status.HTTP_400_BAD_REQUEST, message="Two colourways have the same id.")

    product = Product(
        slug=data.id,
        name=data.name.strip(),
        description=data.description,
        category=data.category,
        price=data.price,
        currency=data.currency,
        sizes=data.sizes,
        modes=data.modes,
        is_active=data.is_active,
        sort_order=data.sort_order,
    )
    for colour in data.colourways:
        product.colourways.append(
            ProductColourway(
                slug=colour.id, label=colour.label.strip(), hex_code=colour.hex_code,
                available=colour.available, sort_order=colour.sort_order,
            )
        )
    db.add(product)
    db.commit()
    db.refresh(product)
    await invalidate_catalogue(cache, product.slug)
    return _product_payload(product, "Product created successfully.", status.HTTP_201_CREATED)


async def get_product(product_id: str, db: Session):
    return _product_payload(_find_product(db, product_id), "Product retrieved successfully.")


async def update_product(product_id: str, data: ProductUpdate, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    old_slug = product.slug
    changes = data.model_dump(exclude_unset=True)
    if "id" in changes and changes["id"] and changes["id"] != product.slug:
        _ensure_unique_slug(db, changes["id"], exclude_id=product.id)
        product.slug = changes.pop("id")
    else:
        changes.pop("id", None)
    for field in ("name", "currency", "sizes", "modes", "is_active", "sort_order"):
        if field in changes and changes[field] is None:
            changes.pop(field)  # These may not be emptied
    for field, value in changes.items():
        setattr(product, field, value.strip() if field == "name" else value)
    db.commit()
    db.refresh(product)
    await invalidate_catalogue(cache, old_slug, product.slug)
    return _product_payload(product, "Product updated successfully.")


async def delete_product(product_id: str, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    public_ids = [c.garment_image_public_id for c in product.colourways if c.garment_image_public_id]
    db.delete(product)
    db.commit()
    await asyncio.gather(*(storage.delete_image(pid) for pid in public_ids))
    await invalidate_catalogue(cache, product.slug)
    return success_response(status_code=status.HTTP_200_OK, message="Product deleted successfully.")


# ─── Colourways ─────────────────────────────────────────────────────────────────

async def add_colourway(product_id: str, data: ColourwayCreate, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    if any(c.slug == data.id for c in product.colourways):
        return error_response(status_code=status.HTTP_409_CONFLICT, message=f"Colourway '{data.id}' already exists on this product.")
    colourway = ProductColourway(
        slug=data.id, label=data.label.strip(), hex_code=data.hex_code,
        available=data.available, sort_order=data.sort_order,
    )
    product.colourways.append(colourway)
    db.commit()
    db.refresh(colourway)
    await invalidate_catalogue(cache, product.slug)
    return success_response(
        status_code=status.HTTP_201_CREATED,
        message="Colourway added successfully.",
        data=serialize_colourway(colourway, product, admin=True),
    )


async def update_colourway(product_id: str, colourway_id: str, data: ColourwayUpdate, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    colourway = _find_colourway(product, colourway_id)
    changes = data.model_dump(exclude_unset=True)
    new_slug = changes.pop("id", None)
    if new_slug and new_slug != colourway.slug:
        if any(c.slug == new_slug for c in product.colourways):
            return error_response(status_code=status.HTTP_409_CONFLICT, message=f"Colourway '{new_slug}' already exists on this product.")
        colourway.slug = new_slug
    for field, value in changes.items():
        if value is None and field in ("label", "available", "sort_order"):
            continue
        setattr(colourway, field, value.strip() if field == "label" else value)
    db.commit()
    db.refresh(colourway)
    await invalidate_catalogue(cache, product.slug)
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Colourway updated successfully.",
        data=serialize_colourway(colourway, product, admin=True),
    )


async def delete_colourway(product_id: str, colourway_id: str, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    colourway = _find_colourway(product, colourway_id)
    public_id = colourway.garment_image_public_id
    product.colourways.remove(colourway)
    db.commit()
    await storage.delete_image(public_id)
    await invalidate_catalogue(cache, product.slug)
    return success_response(status_code=status.HTTP_200_OK, message="Colourway deleted successfully.")


# ─── Garment pictures ───────────────────────────────────────────────────────────

async def upload_garment_image(product_id: str, colourway_id: str, file: UploadFile, db: Session, cache: Cache):
    """
    Uploads the picture Clothsy will dress the shopper in. Best results: the garment alone on a
    transparent or plain background, front view, at least 768 px tall.
    """
    product = _find_product(db, product_id)
    colourway = _find_colourway(product, colourway_id)

    if not storage.is_configured():
        return error_response(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            message="Picture storage is not configured. Set CLOUDINARY_URL on the server.",
        )

    data = await file.read(MAX_GARMENT_BYTES + 1)
    try:
        await asyncio.to_thread(check_garment_upload, data)
    except ValueError as error:
        return error_response(status_code=status.HTTP_400_BAD_REQUEST, message=str(error))

    variant = f"{product.slug}.{colourway.slug}"
    try:
        stored = await storage.upload_image(data, public_id=variant)
    except Exception:
        return error_response(
            status_code=status.HTTP_502_BAD_GATEWAY, message="The picture could not be uploaded. Try again."
        )

    old_public_id = colourway.garment_image_public_id
    colourway.garment_image_url = stored.url
    colourway.garment_image_public_id = stored.public_id
    colourway.garment_image_version = stored.version
    db.commit()
    db.refresh(colourway)
    if old_public_id and old_public_id != stored.public_id:
        await storage.delete_image(old_public_id)
    await invalidate_catalogue(cache, product.slug)

    return success_response(
        status_code=status.HTTP_200_OK,
        message="Garment picture uploaded successfully.",
        data={
            **serialize_colourway(colourway, product, admin=True),
            "image": {"width": stored.width, "height": stored.height, "format": stored.format, "bytes": stored.bytes},
        },
    )


async def delete_garment_image(product_id: str, colourway_id: str, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    colourway = _find_colourway(product, colourway_id)
    if not colourway.garment_image_public_id:
        return error_response(status_code=status.HTTP_404_NOT_FOUND, message="This colourway has no garment picture.")
    public_id = colourway.garment_image_public_id
    colourway.garment_image_url = None
    colourway.garment_image_public_id = None
    colourway.garment_image_version = None
    db.commit()
    await storage.delete_image(public_id)
    await invalidate_catalogue(cache, product.slug)
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Garment picture removed. Photo try-on is now off for this colourway.",
        data=serialize_colourway(colourway, product, admin=True),
    )
