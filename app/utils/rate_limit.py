"""Small request limits (sign-in, emailed codes, uploads), counted in the cache."""
from fastapi import HTTPException, status

from app.utils.cache import Cache


def too_many(message: str, retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        headers={"Retry-After": str(retry_after)},
        detail={
            "status": "failure",
            "status_code": status.HTTP_429_TOO_MANY_REQUESTS,
            "message": message,
            "data": {"code": "TOO_MANY_REQUESTS", "retry_after_seconds": retry_after},
        },
    )


async def limit(
    cache: Cache, key: str, most: int, seconds: int, message: str = "Too many attempts. Please wait and try again."
) -> None:
    """Allows `most` calls per `seconds` for this key, then answers 429."""
    if await cache.incr(f"limit:{key}", seconds) > most:
        raise too_many(message, seconds)
