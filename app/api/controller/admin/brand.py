from fastapi import Depends
from sqlalchemy.orm import Session

from app.models.admin import Admin
from app.schema.brand import BrandCreate, BrandUpdate, ChartInput
from app.services import brand, get_current_admin
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db


async def list_brands_controller(db: Session = Depends(get_db), _: Admin = Depends(get_current_admin)):
    return await brand.list_brands(db=db)


async def create_brand_controller(
    data: BrandCreate, db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)
):
    return await brand.create_brand(data=data, db=db, cache=cache)


async def rename_brand_controller(
    brand_id: str, data: BrandUpdate, db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await brand.rename_brand(brand_id=brand_id, data=data, db=db, cache=cache)


async def set_chart_controller(
    brand_id: str, data: ChartInput, db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin),
):
    return await brand.set_chart(brand_id=brand_id, data=data, db=db, cache=cache)


async def delete_brand_controller(
    brand_id: str, db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)
):
    return await brand.delete_brand(brand_id=brand_id, db=db, cache=cache)
