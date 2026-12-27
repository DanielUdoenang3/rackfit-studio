from typing import Optional

from fastapi import Depends, File, Query, UploadFile
from sqlalchemy.orm import Session

from app.models.admin import Admin
from app.schema.product import ColourwayCreate, ColourwayUpdate, ProductCreate, ProductImport, ProductUpdate
from app.services import get_current_admin
from app.services.admin.product import (
    add_colourway, create_product, delete_colour_picture, delete_colourway, delete_garment_image, delete_product,
    get_product, import_products, list_products, update_colourway, update_product, upload_colour_picture,
    upload_garment_image,
)
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db

PICTURE = File(..., description="PNG, JPEG or WebP, up to 10 MB, at least 320 px on each side.")


async def list_products_controller(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None, description="Matches name, id or material"),
    category: Optional[str] = Query(None, description="tops, bottoms, shoes or accessories"),
    is_active: Optional[bool] = Query(None),
    db: Session = Depends(get_db),
    _: Admin = Depends(get_current_admin),
):
    return await list_products(db=db, page=page, page_size=page_size, search=search, category=category, is_active=is_active)


async def create_product_controller(
    data: ProductCreate, db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)
):
    return await create_product(data=data, db=db, cache=cache)


async def import_products_controller(
    data: ProductImport, db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)
):
    return await import_products(data=data, db=db, cache=cache)


async def get_product_controller(product_id: str, db: Session = Depends(get_db), _: Admin = Depends(get_current_admin)):
    return await get_product(product_id=product_id, db=db)


async def update_product_controller(
    product_id: str, data: ProductUpdate, db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await update_product(product_id=product_id, data=data, db=db, cache=cache)


async def delete_product_controller(
    product_id: str, db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)
):
    return await delete_product(product_id=product_id, db=db, cache=cache)


async def add_colourway_controller(
    product_id: str, data: ColourwayCreate, db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await add_colourway(product_id=product_id, data=data, db=db, cache=cache)


async def update_colourway_controller(
    product_id: str, colourway_id: str, data: ColourwayUpdate, db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await update_colourway(product_id=product_id, colourway_id=colourway_id, data=data, db=db, cache=cache)


async def delete_colourway_controller(
    product_id: str, colourway_id: str, db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await delete_colourway(product_id=product_id, colourway_id=colourway_id, db=db, cache=cache)


async def upload_garment_image_controller(
    product_id: str, colourway_id: str, file: UploadFile = PICTURE,
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await upload_garment_image(product_id=product_id, colourway_id=colourway_id, file=file, db=db, cache=cache)


async def delete_garment_image_controller(
    product_id: str, colourway_id: str, db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await delete_garment_image(product_id=product_id, colourway_id=colourway_id, db=db, cache=cache)


async def upload_colour_picture_controller(
    product_id: str, colourway_id: str, file: UploadFile = PICTURE,
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await upload_colour_picture(product_id=product_id, colourway_id=colourway_id, file=file, db=db, cache=cache)


async def delete_colour_picture_controller(
    product_id: str, colourway_id: str, db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await delete_colour_picture(product_id=product_id, colourway_id=colourway_id, db=db, cache=cache)
