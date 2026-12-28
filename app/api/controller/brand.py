from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.services.brand import get_public_brand
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db
from app.utils.http_cache import public_json


async def get_brand_controller(
    brand_id: str, request: Request, db: Session = Depends(get_db), cache: Cache = Depends(get_cache)
):
    return public_json(request, await get_public_brand(brand_id=brand_id, db=db, cache=cache))
