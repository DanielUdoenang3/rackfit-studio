from typing import Optional

from fastapi import Depends, Query, Request
from sqlalchemy.orm import Session

from app.services.product import get_public_product, get_public_products
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db
from app.utils.http_cache import public_json


async def list_products_controller(
    request: Request,
    category: Optional[str] = Query(None, description="tops, bottoms, shoes or accessories"),
    db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache),
):
    return public_json(request, await get_public_products(db=db, cache=cache, category=category))


async def get_product_controller(
    product_id: str, request: Request, db: Session = Depends(get_db), cache: Cache = Depends(get_cache)
):
    return public_json(request, await get_public_product(slug=product_id, db=db, cache=cache))
