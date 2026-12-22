import asyncio

from fastapi import status
from sqlalchemy import text

from app.utils.cache import Cache
from app.utils.custom_response import error_response, success_response
from app.utils.database import SessionLocal
from app.utils.settings import settings


def _database_ok() -> bool:
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def health_check(cache: Cache):
    """For uptime checks: 200 when the database and the cache answer, otherwise 503."""
    database_ok = await asyncio.to_thread(_database_ok)
    cache_ok = await cache.ping()
    if not (database_ok and cache_ok):
        return error_response(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            message="Service is not healthy.",
            data={"ok": False},
        )
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Service is healthy.",
        data={"ok": True, "photo_try_on": settings.photo_mode, "cache": cache.backend},
    )
