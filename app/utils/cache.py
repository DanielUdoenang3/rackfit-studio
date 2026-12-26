"""
Short-lived storage: rate limits, quota counters, locks and cached lookups.

PostgreSQL is the main database and holds everything that matters (products, try-ons,
credit history). This layer only exists to make things fast:

- If REDIS_URL is set, Redis is used.
- If REDIS_URL is not set, the same operations run against the cache_entries table in
  PostgreSQL, using atomic INSERT ... ON CONFLICT statements, so behaviour is identical.
- If Redis stops answering while the API runs (or is down at startup), ResilientCache
  switches to PostgreSQL at once and tries Redis again every 30 seconds, so a Redis outage
  never takes the site down.

get_or_set() is the cache-aside helper every cached endpoint uses: one request rebuilds an
expired value while the others wait briefly for it (no stampede on the database), and
"not found" answers are cached too, so unknown ids cannot hammer the database.

Nothing stored here may contain a photo, a file name, a network address or a body
measurement (guide, Appendix C).
"""
import asyncio
import json
import logging
import time
from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import text

from app.utils.database import SessionLocal
from app.utils.settings import settings

log = logging.getLogger(__name__)


class Cache(ABC):
    backend: str = "unknown"

    @abstractmethod
    async def incr(self, key: str, ttl_seconds: int, amount: int = 1) -> int:
        """Adds amount to a counter and returns the new total. A new counter lives ttl_seconds."""

    @abstractmethod
    async def read_counter(self, key: str) -> int:
        """The current value of a counter, or 0."""

    @abstractmethod
    async def acquire(self, key: str, ttl_seconds: float) -> bool:
        """Takes a lock for ttl_seconds. Only one caller can win until it expires."""

    @abstractmethod
    async def get(self, key: str) -> Optional[str]: ...

    @abstractmethod
    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...

    @abstractmethod
    async def delete(self, *keys: str) -> None: ...

    @abstractmethod
    async def ping(self) -> bool: ...

    async def sweep(self) -> None:
        """Removes expired entries, where the backend does not do it by itself."""

    async def close(self) -> None:
        """Releases connections."""


class RedisCache(Cache):
    backend = "redis"

    def __init__(self, client):
        self.redis = client

    async def incr(self, key: str, ttl_seconds: int, amount: int = 1) -> int:
        value = await self.redis.incrby(key, amount)
        if await self.redis.ttl(key) == -1:  # New key: give it a lifetime
            await self.redis.expire(key, ttl_seconds)
        return int(value)

    async def read_counter(self, key: str) -> int:
        value = await self.redis.get(key)
        return int(value) if value else 0

    async def acquire(self, key: str, ttl_seconds: float) -> bool:
        return bool(await self.redis.set(key, "1", nx=True, px=max(1, int(ttl_seconds * 1000))))

    async def get(self, key: str) -> Optional[str]:
        value = await self.redis.get(key)
        if value is None:
            return None
        return value.decode() if isinstance(value, bytes) else value

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        await self.redis.set(key, value, ex=ttl_seconds)

    async def delete(self, *keys: str) -> None:
        if keys:
            await self.redis.delete(*keys)

    async def ping(self) -> bool:
        try:
            return bool(await self.redis.ping())
        except Exception:
            return False

    async def close(self) -> None:
        await self.redis.aclose()


class PostgresCache(Cache):
    backend = "postgres"

    def __init__(self, session_factory=SessionLocal):
        self.session_factory = session_factory

    def _run(self, sql: str, params: dict, fetch: bool = True):
        with self.session_factory() as db:
            result = db.execute(text(sql), params)
            row = result.first() if fetch else None
            db.commit()
            return row

    async def _exec(self, sql: str, params: dict, fetch: bool = True):
        return await asyncio.to_thread(self._run, sql, params, fetch)

    async def incr(self, key: str, ttl_seconds: int, amount: int = 1) -> int:
        row = await self._exec(
            """
            INSERT INTO cache_entries (key, counter, expires_at)
            VALUES (:key, :amount, now() + make_interval(secs => :ttl))
            ON CONFLICT (key) DO UPDATE SET
                counter = CASE WHEN cache_entries.expires_at <= now()
                               THEN EXCLUDED.counter ELSE cache_entries.counter + EXCLUDED.counter END,
                expires_at = CASE WHEN cache_entries.expires_at <= now()
                                  THEN EXCLUDED.expires_at ELSE cache_entries.expires_at END
            RETURNING counter
            """,
            {"key": key, "amount": amount, "ttl": ttl_seconds},
        )
        return int(row[0])

    async def read_counter(self, key: str) -> int:
        row = await self._exec(
            "SELECT counter FROM cache_entries WHERE key = :key AND expires_at > now()", {"key": key}
        )
        return int(row[0]) if row else 0

    async def acquire(self, key: str, ttl_seconds: float) -> bool:
        row = await self._exec(
            """
            INSERT INTO cache_entries (key, counter, expires_at)
            VALUES (:key, 1, now() + make_interval(secs => :ttl))
            ON CONFLICT (key) DO UPDATE SET counter = 1, expires_at = EXCLUDED.expires_at
                WHERE cache_entries.expires_at <= now()
            RETURNING key
            """,
            {"key": key, "ttl": float(ttl_seconds)},
        )
        return row is not None

    async def get(self, key: str) -> Optional[str]:
        row = await self._exec(
            "SELECT value FROM cache_entries WHERE key = :key AND expires_at > now()", {"key": key}
        )
        return row[0] if row else None

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        await self._exec(
            """
            INSERT INTO cache_entries (key, value, counter, expires_at)
            VALUES (:key, :value, 0, now() + make_interval(secs => :ttl))
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, expires_at = EXCLUDED.expires_at
            """,
            {"key": key, "value": value, "ttl": ttl_seconds},
            fetch=False,
        )

    async def delete(self, *keys: str) -> None:
        if keys:
            await self._exec("DELETE FROM cache_entries WHERE key = ANY(:keys)", {"keys": list(keys)}, fetch=False)

    async def ping(self) -> bool:
        try:
            await self._exec("SELECT 1", {})
            return True
        except Exception:
            return False

    async def sweep(self) -> None:
        await self._exec("DELETE FROM cache_entries WHERE expires_at <= now()", {}, fetch=False)


class ResilientCache(Cache):
    """
    Redis first, PostgreSQL when Redis fails. After a failure, every call goes to PostgreSQL
    for RETRY_SECONDS, then Redis is tried again (a simple circuit breaker).

    During an outage, counters (limits) live in PostgreSQL; when Redis comes back they continue
    from Redis. At worst a visitor gets a few extra tries during the switch: limits protect
    credits, and the site-wide daily cap still applies.
    """

    RETRY_SECONDS = 30.0

    def __init__(self, primary: Cache, fallback: Cache):
        self.primary = primary
        self.fallback = fallback
        self._down_until = 0.0

    @property
    def backend(self) -> str:  # type: ignore[override]
        return "redis" if self._redis_up() else "postgres (redis unavailable)"

    def _redis_up(self) -> bool:
        return time.monotonic() >= self._down_until

    def _trip(self, error: BaseException) -> None:
        if self._redis_up():
            log.warning("Redis failed (%s). Using PostgreSQL for the cache for %ss.", type(error).__name__, int(self.RETRY_SECONDS))
        self._down_until = time.monotonic() + self.RETRY_SECONDS

    async def _call(self, name: str, *args):
        if self._redis_up():
            try:
                return await getattr(self.primary, name)(*args)
            except Exception as error:  # Connection refused, timeout, reset, ...
                self._trip(error)
        return await getattr(self.fallback, name)(*args)

    async def incr(self, key, ttl_seconds, amount=1):
        return await self._call("incr", key, ttl_seconds, amount)

    async def read_counter(self, key):
        return await self._call("read_counter", key)

    async def acquire(self, key, ttl_seconds):
        return await self._call("acquire", key, ttl_seconds)

    async def get(self, key):
        return await self._call("get", key)

    async def set(self, key, value, ttl_seconds):
        return await self._call("set", key, value, ttl_seconds)

    async def delete(self, *keys):
        # Delete from both, so nothing stale is served after Redis comes back.
        if self._redis_up():
            try:
                await self.primary.delete(*keys)
            except Exception as error:
                self._trip(error)
        await self.fallback.delete(*keys)

    async def ping(self) -> bool:
        if self._redis_up():
            if await self.primary.ping():
                return True
            self._trip(ConnectionError("ping failed"))
        return await self.fallback.ping()

    async def sweep(self) -> None:
        await self.fallback.sweep()

    async def close(self) -> None:
        await self.primary.close()


# ─── Cache-aside helper ─────────────────────────────────────────────────────────

LOCK_SECONDS = 5
WAIT_STEP = 0.05
WAIT_STEPS = 40          # Wait up to 2 s for another request to fill the cache


async def get_or_set(
    cache: Cache,
    key: str,
    ttl_seconds: int,
    loader: Callable[[], Awaitable[Any]],
    missing_ttl_seconds: int = 60,
) -> Any:
    """
    Returns the cached value for key, or runs loader() once to build it.

    - The value must be JSON-serialisable. None means "not found" and is cached for
      missing_ttl_seconds, so repeated requests for unknown ids stay off the database.
    - Only one request rebuilds an expired value (a short lock); the others wait for it.
    - If the cache itself fails, the loader still runs: caching never breaks a request.
    """
    try:
        cached = await cache.get(key)
    except Exception:
        log.warning("cache read failed for %s", key)
        return await loader()
    if cached is not None:
        return json.loads(cached)["v"]

    lock = f"lock:{key}"
    try:
        have_lock = await cache.acquire(lock, LOCK_SECONDS)
    except Exception:
        have_lock = True  # Cannot coordinate: just build it

    if not have_lock:
        for _ in range(WAIT_STEPS):
            await asyncio.sleep(WAIT_STEP)
            try:
                cached = await cache.get(key)
            except Exception:
                break
            if cached is not None:
                return json.loads(cached)["v"]

    try:
        value = await loader()
        try:
            await cache.set(key, json.dumps({"v": value}, default=str), ttl_seconds if value is not None else missing_ttl_seconds)
        except Exception:
            log.warning("cache write failed for %s", key)
        return value
    finally:
        if have_lock:
            try:
                await cache.delete(lock)
            except Exception:
                pass


# ─── The process-wide cache ─────────────────────────────────────────────────────

_cache: Optional[Cache] = None


async def init_cache() -> Cache:
    """Chooses the backend once, at startup."""
    global _cache
    if settings.REDIS_URL:
        import redis.asyncio as aioredis

        client = aioredis.from_url(
            settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2, health_check_interval=30
        )
        _cache = ResilientCache(RedisCache(client), PostgresCache())
        if await _cache.primary.ping():
            log.info("Cache backend: Redis (PostgreSQL as fallback)")
        else:
            _cache._trip(ConnectionError("no answer at startup"))
            log.warning("REDIS_URL is set but Redis did not answer. Using PostgreSQL until it does.")
        return _cache
    _cache = PostgresCache()
    log.info("Cache backend: PostgreSQL (REDIS_URL not set)")
    return _cache


def set_cache(cache: Optional[Cache]) -> None:
    global _cache
    _cache = cache


def get_cache() -> Cache:
    """FastAPI dependency and plain helper."""
    global _cache
    if _cache is None:  # Before startup (scripts): PostgreSQL always works
        _cache = PostgresCache()
    return _cache


async def close_cache() -> None:
    global _cache
    if _cache is not None:
        await _cache.close()
    _cache = None
