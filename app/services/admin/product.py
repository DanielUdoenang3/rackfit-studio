"""
Admin product management: products in the frontend's catalogue shape, their colourways, garment
pictures (sent to Clothsy) and colour pictures (shown in the shop), both stored on Cloudinary,
and bulk import of an existing catalogue.

Every change is checked against the full catalogue contract before it is saved, and clears the
shop's product caches so the change shows up at once.
"""
import asyncio
from typing import Optional

from fastapi import UploadFile, status
from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.brand import Brand
from app.models.product import CATEGORIES, Product, ProductColourway
from app.schema.product import (
    ColourwayCreate, ColourwayUpdate, ProductCreate, ProductFields, ProductImport, ProductUpdate,
)
from app.services.photo import MAX_GARMENT_BYTES, check_garment_upload
from app.services.product import (
    invalidate_catalogue, serialize_colourway, serialize_product, with_colours_and_stock,
)
from app.utils import cloudinary as storage
from app.utils.cache import Cache
from app.utils.custom_response import error_response, success_response


# ─── Lookups and helpers ────────────────────────────────────────────────────────

def _find_product(db: Session, product_id: str) -> Product:
    """Accepts the product's id (slug, e.g. halo-bomber) or its internal uuid."""
    product = (
        db.query(Product)
        .options(with_colours_and_stock())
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


def _validation_failed(error: ValidationError):
    errors = [
        {"field": ".".join(str(p) for p in e["loc"]) or "product", "message": e["msg"].removeprefix("Value error, ")}
        for e in error.errors()
    ]
    error_response(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, message="Validation error.", data={"errors": errors})


def _check_brands(db: Session, *products: ProductFields) -> None:
    """422 for a brand that does not exist, naming the field like every other mistake."""
    asked = {p.brand_id for p in products if p.brand_id}
    unknown = asked - set(db.scalars(select(Brand.id).where(Brand.id.in_(asked)))) if asked else set()
    if unknown:
        error_response(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, message="Validation error.", data={"errors": [
            {"field": "brandId", "message": f"There is no brand '{brand}'. Add it first."} for brand in sorted(unknown)
        ]})


def _apply(product: Product, fields: ProductFields) -> None:
    """Copies validated product fields onto the row. Nested data is stored camelCase, as served."""
    product.slug = fields.id
    product.name = fields.name.strip()
    product.category = fields.category
    product.summary = fields.summary.strip()
    product.material = fields.material.strip()
    product.stretch = fields.stretch
    product.tolerance = dict(fields.tolerance) if fields.tolerance else None
    product.stretch_percent = fields.stretch_percent.model_dump() if fields.stretch_percent else None
    product.toe_shape = fields.toe_shape
    product.brand_id = fields.brand_id or None
    product.price_amount = fields.price.amount
    product.currency = fields.price.currency
    product.price_placeholder = fields.price.placeholder
    product.hero = fields.hero
    product.fresh = fields.fresh
    product.modes = list(fields.modes)
    product.sizes = [s.model_dump(by_alias=True) for s in fields.sizes]
    product.default_size_id = fields.default_size_id
    product.compare_size_ids = list(fields.compare_size_ids) if fields.compare_size_ids else None
    product.ease_bands = {point: band.model_dump() for point, band in fields.ease_bands.items()}
    product.asset = fields.asset.model_dump(by_alias=True)
    product.rights = fields.rights.model_dump()
    product.is_active = fields.is_active
    product.sort_order = fields.sort_order


def _current_fields(product: Product) -> dict:
    return {
        "id": product.slug,
        "name": product.name,
        "category": product.category,
        "summary": product.summary,
        "material": product.material,
        "stretch": product.stretch,
        "tolerance": product.tolerance,
        "stretch_percent": product.stretch_percent,
        "toe_shape": product.toe_shape,
        "brand_id": product.brand_id,
        "price": {"amount": product.price_amount, "currency": product.currency, "placeholder": product.price_placeholder},
        "hero": product.hero,
        "fresh": product.fresh,
        "modes": list(product.modes or []),
        "sizes": list(product.sizes or []),
        "default_size_id": product.default_size_id,
        "compare_size_ids": product.compare_size_ids,
        "ease_bands": dict(product.ease_bands or {}),
        "asset": dict(product.asset or {}),
        "rights": dict(product.rights or {}),
        "is_active": product.is_active,
        "sort_order": product.sort_order,
    }


FINER_SIZING = ("tolerance", "stretch_percent", "toe_shape", "brand_id")


def _order(colour: ColourwayCreate, position: int) -> int:
    """Colours keep the order they were sent in, unless sortOrder is given."""
    return colour.sort_order if "sort_order" in colour.model_fields_set else position


def _new_colourway(colour: ColourwayCreate, position: int = 0) -> ProductColourway:
    return ProductColourway(
        slug=colour.id, label=colour.label.strip(), hex=colour.hex, trim_hex=colour.trim_hex,
        available=colour.available, sort_order=_order(colour, position),
    )


def _payload(product: Product, message: str, status_code: int = status.HTTP_200_OK):
    return success_response(status_code=status_code, message=message, data=serialize_product(product, admin=True))


def _colour_payload(colourway: ProductColourway, message: str, status_code: int = status.HTTP_200_OK, **extra):
    return success_response(status_code=status_code, message=message, data={**serialize_colourway(colourway, admin=True), **extra})


async def _delete_pictures(*public_ids: Optional[str]) -> None:
    await asyncio.gather(*(storage.delete_image(pid) for pid in public_ids if pid))


# ─── Products ───────────────────────────────────────────────────────────────────

async def list_products(
    db: Session,
    page: int = 1,
    page_size: int = 20,
    search: Optional[str] = None,
    category: Optional[str] = None,
    is_active: Optional[bool] = None,
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    query = db.query(Product).options(with_colours_and_stock())
    if search:
        pattern = f"%{search.strip()}%"
        query = query.filter(or_(Product.name.ilike(pattern), Product.slug.ilike(pattern), Product.material.ilike(pattern)))
    if category:
        if category not in CATEGORIES:
            return error_response(status_code=status.HTTP_400_BAD_REQUEST, message=f"category must be one of: {', '.join(CATEGORIES)}.")
        query = query.filter(Product.category == category)
    if is_active is not None:
        query = query.filter(Product.is_active.is_(is_active))

    total = query.count()
    products = query.order_by(Product.sort_order, Product.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Products retrieved successfully.",
        data={
            "products": [serialize_product(p, admin=True) for p in products],
            "pagination": {"page": page, "page_size": page_size, "total": total, "total_pages": (total + page_size - 1) // page_size},
        },
    )


async def create_product(data: ProductCreate, db: Session, cache: Cache):
    _ensure_unique_slug(db, data.id)
    _check_brands(db, data)
    product = Product()
    _apply(product, data)
    for position, colour in enumerate(data.colorways):
        product.colourways.append(_new_colourway(colour, position))
    db.add(product)
    db.commit()
    db.refresh(product)
    await invalidate_catalogue(cache, product.slug)
    return _payload(product, "Product created successfully.", status.HTTP_201_CREATED)


async def get_product(product_id: str, db: Session):
    return _payload(_find_product(db, product_id), "Product retrieved successfully.")


async def update_product(product_id: str, data: ProductUpdate, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    old_slug = product.slug
    merged = {**_current_fields(product), **data.model_dump(exclude_unset=True)}
    try:
        fields = ProductFields.model_validate(merged)  # The whole product must still be valid
    except ValidationError as error:
        _validation_failed(error)
    if fields.id != old_slug:
        _ensure_unique_slug(db, fields.id, exclude_id=product.id)
    _check_brands(db, fields)
    _apply(product, fields)
    db.commit()
    db.refresh(product)
    await invalidate_catalogue(cache, old_slug, product.slug)
    return _payload(product, "Product updated successfully.")


async def delete_product(product_id: str, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    slug = product.slug
    pictures = [pid for c in product.colourways for pid in (c.garment_image_public_id, c.picture_public_id)]
    db.delete(product)
    db.commit()
    await _delete_pictures(*pictures)
    await invalidate_catalogue(cache, slug)
    return success_response(status_code=status.HTTP_200_OK, message="Product deleted successfully.")


async def import_products(data: ProductImport, db: Session, cache: Cache):
    """
    Creates or replaces products by id, all in one transaction. Colourways are matched by id:
    existing ones keep their uploaded pictures, new ones are added, and ones missing from the
    import are removed.

    A real price is never replaced by a sample one. The frontend's catalogue holds sample prices,
    so without this, importing it a second time would undo every price an admin has set.
    Finer sizing (tolerance, stretchPercent, toeShape, brandId) that is not sent is kept too.
    """
    ids = [p.id for p in data.products]
    if len(set(ids)) != len(ids):
        return error_response(status_code=status.HTTP_400_BAD_REQUEST, message="The same product id appears twice.")

    _check_brands(db, *data.products)
    existing = {
        p.slug: p
        for p in db.query(Product).options(with_colours_and_stock()).filter(Product.slug.in_(ids)).all()
    }
    created, updated, prices_kept, removed_pictures = [], [], [], []
    for item in data.products:
        product = existing.get(item.id)
        if product is None:
            product = Product()
            db.add(product)
            created.append(item.id)
        else:
            updated.append(item.id)
            kept = {f: getattr(product, f) for f in FINER_SIZING if f not in item.model_fields_set}
            try:  # Checked again: what is kept may not suit what was sent
                item = ProductCreate.model_validate({**item.model_dump(exclude_unset=True), **kept})
            except ValidationError as error:
                db.rollback()
                _validation_failed(error)
            if item.price.placeholder and not product.price_placeholder:
                item.price = item.price.model_copy(update={
                    "amount": product.price_amount, "currency": product.currency, "placeholder": False,
                })
                prices_kept.append(item.id)
        _apply(product, item)

        by_slug = {c.slug: c for c in product.colourways}
        keep = set()
        for position, colour in enumerate(item.colorways):
            keep.add(colour.id)
            row = by_slug.get(colour.id)
            if row is None:
                product.colourways.append(_new_colourway(colour, position))
            else:
                row.label, row.hex, row.trim_hex = colour.label.strip(), colour.hex, colour.trim_hex
                row.available, row.sort_order = colour.available, _order(colour, position)
        for slug, row in by_slug.items():
            if slug not in keep:
                removed_pictures += [row.garment_image_public_id, row.picture_public_id]
                product.colourways.remove(row)

    db.commit()
    await _delete_pictures(*removed_pictures)
    await invalidate_catalogue(cache, *ids)
    return success_response(
        status_code=status.HTTP_200_OK,
        message=f"Imported {len(ids)} products.",
        data={"created": created, "updated": updated, "prices_kept": prices_kept},
    )


# ─── Colourways ─────────────────────────────────────────────────────────────────

async def add_colourway(product_id: str, data: ColourwayCreate, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    if any(c.slug == data.id for c in product.colourways):
        return error_response(status_code=status.HTTP_409_CONFLICT, message=f"Colourway '{data.id}' already exists on this product.")
    colourway = _new_colourway(data, position=len(product.colourways))  # Added at the end
    product.colourways.append(colourway)
    db.commit()
    db.refresh(colourway)
    await invalidate_catalogue(cache, product.slug)
    return _colour_payload(colourway, "Colourway added successfully.", status.HTTP_201_CREATED)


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
        if value is not None:
            setattr(colourway, field, value.strip() if field == "label" else value)
    db.commit()
    db.refresh(colourway)
    await invalidate_catalogue(cache, product.slug)
    return _colour_payload(colourway, "Colourway updated successfully.")


async def delete_colourway(product_id: str, colourway_id: str, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    colourway = _find_colourway(product, colourway_id)
    if len(product.colourways) == 1:
        return error_response(status_code=status.HTTP_400_BAD_REQUEST, message="A product needs at least one colourway.")
    pictures = (colourway.garment_image_public_id, colourway.picture_public_id)
    product.colourways.remove(colourway)
    db.commit()
    await _delete_pictures(*pictures)
    await invalidate_catalogue(cache, product.slug)
    return success_response(status_code=status.HTTP_200_OK, message="Colourway deleted successfully.")


# ─── Pictures (Cloudinary) ──────────────────────────────────────────────────────

async def _upload(file: UploadFile, public_id: str):
    if not storage.is_configured():
        error_response(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            message="Picture storage is not configured. Set CLOUDINARY_URL on the server.",
        )
    data = await file.read(MAX_GARMENT_BYTES + 1)
    try:
        await asyncio.to_thread(check_garment_upload, data)
    except ValueError as error:
        error_response(status_code=status.HTTP_400_BAD_REQUEST, message=str(error))
    try:
        return await storage.upload_image(data, public_id=public_id)
    except Exception:
        error_response(status_code=status.HTTP_502_BAD_GATEWAY, message="The picture could not be uploaded. Try again.")


def _image_info(stored) -> dict:
    return {"width": stored.width, "height": stored.height, "format": stored.format, "bytes": stored.bytes}


async def upload_garment_image(product_id: str, colourway_id: str, file: UploadFile, db: Session, cache: Cache):
    """
    The picture Clothsy dresses the shopper in. Uploading one turns `photo` on for this colour.
    Best results: the garment alone, front view, on a transparent or plain background.
    """
    product = _find_product(db, product_id)
    colourway = _find_colourway(product, colourway_id)
    stored = await _upload(file, f"{product.slug}.{colourway.slug}")
    old = colourway.garment_image_public_id
    colourway.garment_image_url = stored.url
    colourway.garment_image_public_id = stored.public_id
    colourway.garment_image_version = stored.version
    db.commit()
    db.refresh(colourway)
    if old and old != stored.public_id:
        await _delete_pictures(old)
    await invalidate_catalogue(cache, product.slug)
    return _colour_payload(colourway, "Garment picture uploaded successfully.", image=_image_info(stored))


async def delete_garment_image(product_id: str, colourway_id: str, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    colourway = _find_colourway(product, colourway_id)
    if not colourway.garment_image_public_id:
        return error_response(status_code=status.HTTP_404_NOT_FOUND, message="This colourway has no garment picture.")
    old = colourway.garment_image_public_id
    colourway.garment_image_url = colourway.garment_image_public_id = colourway.garment_image_version = None
    db.commit()
    db.refresh(colourway)
    await _delete_pictures(old)
    await invalidate_catalogue(cache, product.slug)
    return _colour_payload(colourway, "Garment picture removed. Photo try-on is now off for this colourway.")


async def upload_colour_picture(product_id: str, colourway_id: str, file: UploadFile, db: Session, cache: Cache):
    """A display picture for a colour that has no rendered still (served as `picture`)."""
    product = _find_product(db, product_id)
    colourway = _find_colourway(product, colourway_id)
    stored = await _upload(file, f"{product.slug}.{colourway.slug}.picture")
    old = colourway.picture_public_id
    colourway.picture_url = stored.url
    colourway.picture_public_id = stored.public_id
    db.commit()
    db.refresh(colourway)
    if old and old != stored.public_id:
        await _delete_pictures(old)
    await invalidate_catalogue(cache, product.slug)
    return _colour_payload(colourway, "Colour picture uploaded successfully.", image=_image_info(stored))


async def delete_colour_picture(product_id: str, colourway_id: str, db: Session, cache: Cache):
    product = _find_product(db, product_id)
    colourway = _find_colourway(product, colourway_id)
    if not colourway.picture_public_id:
        return error_response(status_code=status.HTTP_404_NOT_FOUND, message="This colourway has no colour picture.")
    old = colourway.picture_public_id
    colourway.picture_url = colourway.picture_public_id = None
    db.commit()
    db.refresh(colourway)
    await _delete_pictures(old)
    await invalidate_catalogue(cache, product.slug)
    return _colour_payload(colourway, "Colour picture removed.")

