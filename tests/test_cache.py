"""Caching: Redis with PostgreSQL fallback, stampede protection, ETags and invalidation."""
import asyncio

import fakeredis
import pytest

from app.utils.cache import PostgresCache, RedisCache, ResilientCache, get_or_set, set_cache
from tests.conftest import ORIGIN, form, make_photo, product_input, sign_in
from tests.test_admin import auth, super_admin  # noqa: F401  (fixture)


@pytest.fixture
def flaky():
    """Redis that can be switched off and on, with PostgreSQL as the fallback."""
    server = fakeredis.FakeServer()
    cache = ResilientCache(RedisCache(fakeredis.FakeAsyncRedis(server=server)), PostgresCache())
    set_cache(cache)
    yield server, cache
    set_cache(None)


# ─── Redis → PostgreSQL ─────────────────────────────────────────────────────────

async def test_switches_to_postgres_when_redis_fails_and_back_when_it_returns(flaky, monkeypatch):
    server, cache = flaky
    await cache.set("k", "from-redis", 60)
    assert cache.backend == "redis"

    server.connected = False                       # Redis goes down
    assert await cache.get("k") is None            # Served by PostgreSQL (empty), no error
    assert cache.backend == "postgres (redis unavailable)"
    await cache.set("k", "from-postgres", 60)
    assert await cache.get("k") == "from-postgres"
    assert await cache.incr("counter", 60) == 1    # Limits keep working
    assert await cache.acquire("lock", 2) is True  # Locks keep working
    assert await cache.ping() is True              # Health stays green

    server.connected = True                        # Redis is back...
    assert await cache.get("k") == "from-postgres"  # ...but the breaker waits 30 s first
    monkeypatch.setattr(ResilientCache, "RETRY_SECONDS", 0.0)
    cache._down_until = 0.0
    assert await cache.get("k") == "from-redis"    # Back on Redis
    assert cache.backend == "redis"


async def test_delete_clears_both_stores(flaky):
    server, cache = flaky
    await cache.set("k", "redis", 60)
    await cache.fallback.set("k", "postgres", 60)
    await cache.delete("k")
    assert await cache.primary.get("k") is None and await cache.fallback.get("k") is None


async def test_site_keeps_working_when_redis_dies(client, flaky, product, simulated):
    server, _ = flaky
    server.connected = False
    assert (await client.get("/api/v1/products")).status_code == 200
    assert (await client.get("/api/v1/products/halo-bomber")).status_code == 200
    assert (await client.get("/api/v1/photo-status")).status_code == 200
    sign_in(client)
    started = await client.post("/api/v1/try-ons", data=form(), files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN)
    assert started.status_code == 202
    health = (await client.get("/api/v1/health")).json()["data"]
    assert health["ok"] is True and health["cache"] == "postgres (redis unavailable)"


# ─── get_or_set ─────────────────────────────────────────────────────────────────

async def test_only_one_request_rebuilds_a_cold_value(cache):
    calls = 0

    async def loader():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.2)   # A slow database query
        return {"answer": 42}

    results = await asyncio.gather(*(get_or_set(cache, "cold", 60, loader) for _ in range(25)))
    assert calls == 1
    assert all(r == {"answer": 42} for r in results)


async def test_not_found_is_cached_too(cache):
    calls = 0

    async def loader():
        nonlocal calls
        calls += 1
        return None

    for _ in range(5):
        assert await get_or_set(cache, "missing", 60, loader) is None
    assert calls == 1


async def test_a_broken_cache_never_breaks_the_request():
    class Broken(PostgresCache):
        async def get(self, key):
            raise ConnectionError("down")

    async def loader():
        return {"ok": True}

    assert await get_or_set(Broken(), "k", 60, loader) == {"ok": True}


# ─── Endpoints ──────────────────────────────────────────────────────────────────

async def test_product_replies_carry_an_etag_and_answer_304(client, cache, product):
    for path in ("/api/v1/products", "/api/v1/products/halo-bomber"):
        first = await client.get(path)
        assert first.status_code == 200
        assert first.headers["cache-control"].startswith("public, max-age=60")
        etag = first.headers["etag"]
        again = await client.get(path, headers={"If-None-Match": etag})
        assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == etag


async def test_try_on_replies_are_never_publicly_cacheable(client, cache, product, simulated):
    sign_in(client)
    started = await client.post("/api/v1/try-ons", data=form(), files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN)
    assert started.headers["cache-control"] == "no-store"
    polled = await client.get(f"/api/v1/try-ons/{started.json()['data']['id']}")
    assert polled.headers["cache-control"] == "no-store" and "etag" not in polled.headers


async def test_unknown_product_then_created_shows_up_at_once(client, cache, super_admin):  # noqa: F811
    assert (await client.get("/api/v1/products/new-coat")).status_code == 404   # "Not found" is now cached
    headers = await auth(client)
    created = await client.post("/api/v1/admin/products", headers=headers, json=product_input("new-coat", name="New Coat"))
    assert created.status_code == 201
    assert (await client.get("/api/v1/products/new-coat")).status_code == 200   # Cleared on create


async def test_variant_lookup_is_cached_and_cleared_by_admin(client, cache, product, simulated, super_admin):  # noqa: F811
    from sqlalchemy import text

    from app.utils.database import engine

    sign_in(client)
    first = await client.post("/api/v1/try-ons", data=form(key="key-000000000000000a"),
                              files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN)
    assert first.status_code == 202

    # Changed behind the API's back: still served from the cache
    with engine.begin() as conn:
        conn.execute(text("UPDATE product_colourways SET available = false WHERE slug = 'lilac'"))
    again = await client.post("/api/v1/try-ons", data=form(key="key-000000000000000b"),
                              files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN)
    assert again.status_code == 202

    # The same change made through the admin API takes effect at once
    headers = await auth(client)
    await client.patch("/api/v1/admin/products/halo-bomber/colourways/lilac", headers=headers, json={"available": False})
    refused = await client.post("/api/v1/try-ons", data=form(key="key-000000000000000c"),
                                files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN)
    assert refused.json()["data"]["code"] == "PRODUCT_UNAVAILABLE"


async def test_admin_stats_are_cached_but_today_is_live(client, cache, super_admin, db):  # noqa: F811
    from datetime import datetime, timedelta, timezone

    from app.models.try_on import TryOn

    headers = await auth(client)
    first = (await client.get("/api/v1/admin/try-ons/stats?days=7", headers=headers)).json()["data"]
    now = datetime.now(timezone.utc)
    db.add(TryOn(idempotency_key="k", variant_id="a.b", title="A, B", consent_version="2026-12-15",
                 status="ready", created_at=now, finished_at=now, expires_at=now + timedelta(hours=1)))
    db.commit()
    day = now.strftime("%Y%m%d")
    await cache.incr(f"quota:global:{day}", 3600, 4)

    second = (await client.get("/api/v1/admin/try-ons/stats?days=7", headers=headers)).json()["data"]
    assert second["totals"] == first["totals"]            # Aggregates: cached for a minute
    assert second["generated_at"] == first["generated_at"]
    assert second["today"]["global_used"] == first["today"]["global_used"] + 4   # Live
