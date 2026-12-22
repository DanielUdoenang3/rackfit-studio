"""
Short-lived storage: rate limits, quota counters, locks and cached lookups.

PostgreSQL is the main database and holds everything that matters (products, try-ons,
credit history). This layer only exists to make things fast:

- If REDIS_URL is set and Redis answers, it is used.
- Otherwise the same operations run against the cache_entries table in PostgreSQL,
  using atomic INSERT ... ON CONFLICT statements, so behaviour is identical.

Nothing stored here may contain a photo, a file name, a network address or a body
measurement (guide, Appendix C).
"""
import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Optional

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


_cache: Optional[Cache] = None


async def init_cache() -> Cache:
    """Chooses the backend once, at startup."""
    global _cache
    if settings.REDIS_URL:
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(settings.REDIS_URL, socket_connect_timeout=3, socket_timeout=3)
            candidate = RedisCache(client)
            if await candidate.ping():
                _cache = candidate
                log.info("Cache backend: Redis")
                return _cache
            await candidate.close()
            log.warning("REDIS_URL is set but Redis did not answer. Falling back to PostgreSQL for the cache.")
        except Exception:
            log.warning("Could not connect to Redis. Falling back to PostgreSQL for the cache.")
    _cache = PostgresCache()
    log.info("Cache backend: PostgreSQL")
    return _cache


def set_cache(cache: Cache) -> None:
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
