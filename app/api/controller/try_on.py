"""
Try-on Controller

Thin controller layer for photo try-on. Reads the request, the customer and the origin,
then delegates to app.services.try_on.
"""
from typing import Optional

from fastapi import Depends, File, Form, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.services import get_client_fingerprint, get_try_on_customer, require_same_origin
from app.services.providers import ClothsyProvider, get_provider
from app.services.try_on import get_try_on, get_try_on_image, start_try_on
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db


async def start_try_on_controller(
    response: Response,
    photo: Optional[UploadFile] = File(None, description="JPEG or PNG, up to 4 MB. Leave out when sending previous_try_on_id"),
    previous_try_on_id: Optional[str] = Form(None, description="Use the photo of this earlier try-on again"),
    variant_id: Optional[str] = Form(None, description="halo-bomber.lilac, or design.<id> for a shopper's design"),
    idempotency_key: Optional[str] = Form(None, description="16 to 64 letters, digits, _ or -"),
    adult: Optional[str] = Form(None, description='The text "true"'),
    photo_rights: Optional[str] = Form(None, description='The text "true"'),
    consent_version: Optional[str] = Form(None, description='The text "2026-12-15"'),
    _: None = Depends(require_same_origin),
    customer: Customer = Depends(get_try_on_customer),
    client_fp: str = Depends(get_client_fingerprint),
    db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache),
    provider: Optional[ClothsyProvider] = Depends(get_provider),
):
    """Start a photo try-on for the signed-in customer."""
    result = await start_try_on(
        db=db,
        cache=cache,
        provider=provider,
        customer_id=customer.id,
        client_fp=client_fp,
        photo=photo,
        previous_try_on_id=previous_try_on_id,
        variant_id=variant_id,
        idempotency_key=idempotency_key,
        adult=adult,
        photo_rights=photo_rights,
        consent_version=consent_version,
    )
    response.status_code = status.HTTP_202_ACCEPTED
    return result


async def get_try_on_controller(
    job_id: str,
    customer: Customer = Depends(get_try_on_customer),
    db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache),
    provider: Optional[ClothsyProvider] = Depends(get_provider),
):
    """Ask how a try-on is going."""
    return await get_try_on(db=db, cache=cache, provider=provider, customer_id=customer.id, job_id=job_id)


async def get_try_on_image_controller(
    job_id: str,
    customer: Customer = Depends(get_try_on_customer),
    db: Session = Depends(get_db),
    provider: Optional[ClothsyProvider] = Depends(get_provider),
):
    """Load the finished picture (image bytes, not JSON)."""
    return await get_try_on_image(db=db, provider=provider, customer_id=customer.id, job_id=job_id)
