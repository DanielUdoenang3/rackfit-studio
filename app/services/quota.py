"""
Try-on limits (Rule 6: count first, then check).

| Limit                        | Default | Code when reached |
|------------------------------|---------|-------------------|
| Per customer, per day        | 6       | QUOTA_REACHED     |
| Per network address, per day | 20      | QUOTA_REACHED     |
| Whole site, per day          | 35      | QUOTA_REACHED     |
| Whole site, per minute       | 8       | RATE_LIMITED      |

Days are counted in UTC.
"""
from datetime import datetime, timezone
from typing import List, Tuple

from app.utils.cache import Cache
from app.utils.failures import Failure
from app.utils.settings import settings

DAY_SECONDS = 26 * 60 * 60   # A day key lives a little longer than its day
MINUTE_SECONDS = 120


def _day(now: datetime) -> str:
    return now.strftime("%Y%m%d")


def _daily(customer_id: str, client_fp: str, now: datetime) -> List[Tuple[str, int]]:
    day = _day(now)
    return [
        (f"quota:customer:{customer_id}:{day}", settings.TRYON_SESSION_DAILY_LIMIT),
        (f"quota:client:{client_fp}:{day}", settings.TRYON_CLIENT_DAILY_LIMIT),
        (f"quota:global:{day}", settings.TRYON_GLOBAL_DAILY_LIMIT),
    ]


async def take(cache: Cache, customer_id: str, client_fp: str) -> List[str]:
    """
    Takes one try from every limit. Returns the daily keys taken, so the try can be given
    back later. Add first, look at the total, and take it back if it is too high: two
    requests cannot both take the last one.
    """
    now = datetime.now(timezone.utc)
    minute = f"quota:minute:{now.strftime('%Y%m%d%H%M')}"

    if await cache.incr(minute, MINUTE_SECONDS) > settings.TRYON_GLOBAL_MINUTE_LIMIT:
        await cache.incr(minute, MINUTE_SECONDS, -1)
        raise Failure("RATE_LIMITED", retry_after_seconds=max(1, 60 - now.second))

    taken: List[str] = []
    for key, limit in _daily(customer_id, client_fp, now):
        taken.append(key)
        if await cache.incr(key, DAY_SECONDS) > limit:
            await refund(cache, taken)
            await cache.incr(minute, MINUTE_SECONDS, -1)
            raise Failure("QUOTA_REACHED")
    return taken


async def refund(cache: Cache, keys: List[str]) -> None:
    """Gives a try back. Only call this when nothing was spent (Rule 7)."""
    for key in keys:
        await cache.incr(key, DAY_SECONDS, -1)


async def remaining(cache: Cache, customer_id: str | None, client_fp: str) -> int:
    """How many try-ons this visitor may still start today."""
    now = datetime.now(timezone.utc)
    left = []
    for key, limit in _daily(customer_id or "-", client_fp, now):
        used = 0 if (customer_id is None and key.startswith("quota:customer:")) else await cache.read_counter(key)
        left.append(limit - used)
    return max(0, min(left))
