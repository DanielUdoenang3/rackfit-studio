from fastapi import Depends
from sqlalchemy.orm import Session

from app.services.product import get_public_product, get_public_products
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db


async def list_products_controller(db: Session = Depends(get_db), cache: Cache = Depends(get_cache)):
    return await get_public_products(db=db, cache=cache)


async def get_product_controller(product_id: str, db: Session = Depends(get_db), cache: Cache = Depends(get_cache)):
    return await get_public_product(slug=product_id, db=db, cache=cache)
