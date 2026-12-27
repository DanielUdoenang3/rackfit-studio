from typing import Optional

from fastapi import Depends

from app.models.customer import Customer
from app.services import get_client_fingerprint, get_optional_customer
from app.services.health import health_check
from app.services.try_on import get_photo_status
from app.utils.cache import Cache, get_cache


async def photo_status_controller(
    customer: Optional[Customer] = Depends(get_optional_customer),
    client_fp: str = Depends(get_client_fingerprint),
    cache: Cache = Depends(get_cache),
):
    return await get_photo_status(cache=cache, customer_id=customer.id if customer else None, client_fp=client_fp)


async def health_controller(cache: Cache = Depends(get_cache)):
    return await health_check(cache=cache)
