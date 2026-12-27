"""
Cloudinary storage for garment pictures.

Set one variable and nothing else:

    CLOUDINARY_URL=cloudinary://<api_key>:<api_secret>@<cloud_name>

(Copy it from the Cloudinary console: Dashboard -> "API environment variable".)
Pictures go to the folder CLOUDINARY_FOLDER (default rackfit/garments), named after the
variant, e.g. rackfit/garments/halo-bomber.lilac.
"""
import asyncio
import logging
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

import cloudinary
import cloudinary.uploader

from app.utils.settings import settings

log = logging.getLogger(__name__)

_configured = False


class CloudinaryNotConfigured(RuntimeError):
    pass


@dataclass
class StoredImage:
    url: str
    public_id: str
    version: str
    width: int
    height: int
    format: str
    bytes: int


def _configure() -> None:
    global _configured
    if _configured:
        return
    if not settings.CLOUDINARY_URL:
        raise CloudinaryNotConfigured("CLOUDINARY_URL is not set.")
    parsed = urlsplit(settings.CLOUDINARY_URL)
    if parsed.scheme != "cloudinary" or not (parsed.hostname and parsed.username and parsed.password):
        raise CloudinaryNotConfigured("CLOUDINARY_URL must look like cloudinary://<api_key>:<api_secret>@<cloud_name>.")
    cloudinary.config(
        cloud_name=parsed.hostname,
        api_key=parsed.username,
        api_secret=parsed.password,
        secure=True,
    )
    _configured = True


def is_configured() -> bool:
    try:
        _configure()
        return True
    except CloudinaryNotConfigured:
        return False


def _upload(data: bytes, public_id: str, folder: Optional[str]) -> StoredImage:
    _configure()
    result = cloudinary.uploader.upload(
        data,
        folder=folder or settings.CLOUDINARY_FOLDER,
        public_id=public_id,
        overwrite=True,
        invalidate=True,       # Purge the CDN copy of an old picture with the same name
        resource_type="image",
        unique_filename=False,
        use_filename=False,
    )
    return StoredImage(
        url=result["secure_url"],
        public_id=result["public_id"],
        version=str(result.get("version", "")),
        width=int(result.get("width", 0)),
        height=int(result.get("height", 0)),
        format=result.get("format", ""),
        bytes=int(result.get("bytes", 0)),
    )


def _destroy(public_id: str) -> None:
    _configure()
    cloudinary.uploader.destroy(public_id, invalidate=True, resource_type="image")


async def upload_image(data: bytes, public_id: str, folder: Optional[str] = None) -> StoredImage:
    return await asyncio.to_thread(_upload, data, public_id, folder)


async def delete_image(public_id: Optional[str]) -> None:
    if not public_id:
        return
    try:
        await asyncio.to_thread(_destroy, public_id)
    except Exception:
        # A stale picture left on Cloudinary must not block the admin's change.
        log.warning("Could not delete Cloudinary image %s", public_id)
