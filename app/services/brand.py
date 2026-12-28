"""
Brands and their size charts. Public reads are cached like products.

A product shows its brand's name, so renaming a brand also clears the products that carry it.
"""
from itertools import groupby

from fastapi import status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.brand import CUTS, Brand, BrandSize
from app.models.product import CATEGORIES, Product
from app.schema.brand import BrandCreate, BrandUpdate, ChartInput
from app.services.product import CATALOGUE_CACHE_SECONDS, MISSING_CACHE_SECONDS, invalidate_catalogue
from app.utils.cache import Cache, get_or_set
from app.utils.custom_response import error_response, success_response


def _cache_key(brand_id: str) -> str:
    return f"catalogue:brand:v1:{brand_id}"


def _size(size: BrandSize) -> dict:
    out = {"label": size.label}
    if size.body:
        out["body"] = size.body
    if size.foot_length_mm is not None:
        out["footLengthMm"] = float(size.foot_length_mm)
    if size.foot_width_mm is not None:
        out["footWidthMm"] = float(size.foot_width_mm)
    return out


def _chart_of(size: BrandSize) -> tuple:
    return CATEGORIES.index(size.category), CUTS.index(size.cut)


def serialize_brand(brand: Brand) -> dict:
    sizes = sorted(brand.sizes, key=lambda s: (*_chart_of(s), s.position))
    return {
        "id": brand.id, "name": brand.name,
        "charts": [
            {"category": CATEGORIES[category], "cut": CUTS[cut], "sizes": [_size(s) for s in chart]}
            for (category, cut), chart in groupby(sizes, key=_chart_of)
        ],
    }


def _load(db: Session, brand_id: str) -> Brand | None:
    return db.execute(
        select(Brand).options(selectinload(Brand.sizes)).where(Brand.id == brand_id).execution_options(populate_existing=True)
    ).scalar_one_or_none()


def _find(db: Session, brand_id: str) -> Brand:
    brand = _load(db, brand_id)
    if brand is None:
        _not_found()
    return brand


def _not_found():
    error_response(status_code=status.HTTP_404_NOT_FOUND, message="Brand not found.")


def _reply(brand: Brand, message: str, status_code: int = status.HTTP_200_OK):
    return success_response(status_code=status_code, message=message, data={"brand": serialize_brand(brand)})


# ─── Public ─────────────────────────────────────────────────────────────────────

async def get_public_brand(brand_id: str, db: Session, cache: Cache):
    async def load():
        brand = _load(db, brand_id)
        return serialize_brand(brand) if brand else None

    data = await get_or_set(cache, _cache_key(brand_id), CATALOGUE_CACHE_SECONDS, load, MISSING_CACHE_SECONDS)
    if data is None:
        _not_found()
    return success_response(status_code=status.HTTP_200_OK, message="Brand retrieved successfully.", data={"brand": data})


# ─── Admin ──────────────────────────────────────────────────────────────────────

async def list_brands(db: Session):
    brands = db.execute(select(Brand).options(selectinload(Brand.sizes)).order_by(Brand.name, Brand.id)).scalars().all()
    products = dict(db.execute(
        select(Product.brand_id, func.count()).where(Product.brand_id.is_not(None)).group_by(Product.brand_id)
    ).all())
    return success_response(
        status_code=status.HTTP_200_OK, message="Brands retrieved successfully.",
        data={"brands": [{**serialize_brand(b), "products": products.get(b.id, 0)} for b in brands], "total": len(brands)},
    )


async def create_brand(data: BrandCreate, db: Session, cache: Cache):
    db.add(Brand(id=data.id, name=data.name))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return error_response(
            status_code=status.HTTP_409_CONFLICT, message=f"A brand with id '{data.id}' already exists.", data={"code": "BRAND_EXISTS"}
        )
    await cache.delete(_cache_key(data.id))  # It may be remembered as missing
    return _reply(_find(db, data.id), "Brand created.", status.HTTP_201_CREATED)


async def rename_brand(brand_id: str, data: BrandUpdate, db: Session, cache: Cache):
    brand = _find(db, brand_id)
    brand.name = data.name
    db.commit()
    slugs = db.scalars(select(Product.slug).where(Product.brand_id == brand_id)).all()
    await invalidate_catalogue(cache, *slugs)
    await cache.delete(_cache_key(brand_id))
    return _reply(_find(db, brand_id), "Brand updated.")


async def set_chart(brand_id: str, data: ChartInput, db: Session, cache: Cache):
    """Replaces one chart, in one transaction. The brand is locked, so two saves cannot mix."""
    if db.execute(select(Brand.id).where(Brand.id == brand_id).with_for_update()).first() is None:
        db.rollback()
        _not_found()
    db.execute(delete(BrandSize).where(
        BrandSize.brand_id == brand_id, BrandSize.category == data.category, BrandSize.cut == data.cut
    ), execution_options={"synchronize_session": False})
    db.expunge_all()
    db.add_all([
        BrandSize(
            brand_id=brand_id, category=data.category, cut=data.cut, label=size.label, position=position,
            body={part: values.model_dump() for part, values in size.body.items()},
            foot_length_mm=size.foot_length_mm, foot_width_mm=size.foot_width_mm,
        ) for position, size in enumerate(data.sizes)
    ])
    db.commit()
    await cache.delete(_cache_key(brand_id))
    return _reply(_find(db, brand_id), "Size chart saved." if data.sizes else "Size chart removed.")


async def delete_brand(brand_id: str, db: Session, cache: Cache):
    _find(db, brand_id)
    try:  # The database refuses while a product has it, whatever happens at the same moment
        db.execute(delete(Brand).where(Brand.id == brand_id), execution_options={"synchronize_session": False})
        db.commit()
    except IntegrityError:
        db.rollback()
        return error_response(
            status_code=status.HTTP_409_CONFLICT, message="Some products still have this brand. Change those first.",
            data={"code": "BRAND_IN_USE"},
        )
    await cache.delete(_cache_key(brand_id))
    return success_response(status_code=status.HTTP_200_OK, message="Brand deleted.")
