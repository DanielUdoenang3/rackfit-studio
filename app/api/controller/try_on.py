"""
Try-on Controller

Thin controller layer for photo try-on. Reads the request, the cookie and the origin,
then delegates to app.services.try_on.
"""
from typing import Optional

from fastapi import Depends, File, Form, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.services import get_client_fingerprint, get_shopper_session, require_same_origin, require_shopper_session
from app.services.providers import ClothsyProvider, get_provider
from app.services.session import issue_session, set_session_cookie
from app.services.try_on import get_try_on, get_try_on_image, start_try_on
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db


async def start_try_on_controller(
    response: Response,
    photo: Optional[UploadFile] = File(None, description="JPEG or PNG, up to 4 MB"),
    variant_id: Optional[str] = Form(None, description="Product, a dot, then colour: halo-bomber.lilac"),
    idempotency_key: Optional[str] = Form(None, description="16 to 64 letters, digits, _ or -"),
    adult: Optional[str] = Form(None, description='The text "true"'),
    photo_rights: Optional[str] = Form(None, description='The text "true"'),
    consent_version: Optional[str] = Form(None, description='The text "2026-12-15"'),
    _: None = Depends(require_same_origin),
    session_id: Optional[str] = Depends(get_shopper_session),
    client_fp: str = Depends(get_client_fingerprint),
    db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache),
    provider: Optional[ClothsyProvider] = Depends(get_provider),
):
    """Start a photo try-on. Creates the shopper session on the first try-on."""
    new_cookie = None
    if session_id is None:
        session_id, new_cookie = issue_session()

    result = await start_try_on(
        db=db,
        cache=cache,
        provider=provider,
        session_id=session_id,
        client_fp=client_fp,
        photo=photo,
        variant_id=variant_id,
        idempotency_key=idempotency_key,
        adult=adult,
        photo_rights=photo_rights,
        consent_version=consent_version,
    )
    if new_cookie:
        set_session_cookie(response, new_cookie)
    response.status_code = status.HTTP_202_ACCEPTED
    return result


async def get_try_on_controller(
    job_id: str,
    session_id: str = Depends(require_shopper_session),
    db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache),
    provider: Optional[ClothsyProvider] = Depends(get_provider),
):
    """Ask how a try-on is going."""
    return await get_try_on(db=db, cache=cache, provider=provider, session_id=session_id, job_id=job_id)


async def get_try_on_image_controller(
    job_id: str,
    session_id: str = Depends(require_shopper_session),
    db: Session = Depends(get_db),
    provider: Optional[ClothsyProvider] = Depends(get_provider),
):
    """Load the finished picture (image bytes, not JSON)."""
    return await get_try_on_image(db=db, provider=provider, session_id=session_id, job_id=job_id)
