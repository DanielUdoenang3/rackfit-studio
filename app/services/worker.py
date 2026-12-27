"""
Background worker (guide, Section 7).

Moves jobs along even when nobody is watching the page: closes the gap where a finished result
was never collected and a failed try was never given back because the shopper closed the tab.

It runs inside the API process (started from main.py's lifespan). It uses the same refresh()
as the browser's requests, with the same per-job lock, so it can run in several processes and
next to any number of open tabs without asking Clothsy twice.

It does not run all the time. While no try-on is running it sleeps and sends no database
queries at all, so a serverless database (Neon) can scale to zero and stop using compute hours.
Starting a try-on wakes it; it then checks every 2 seconds until every job is finished, does
its housekeeping, and goes back to sleep. It also does one pass at startup, to pick up jobs
that were running when the server restarted.

Housekeeping, done at the end of each busy spell (at most every 10 minutes):
- sweeps expired cache rows when the cache lives in PostgreSQL;
- strips expired try-ons of anything that could link them to a person, keeping only an
  anonymous record (variant, status, times) for the admin dashboard's statistics.
"""
import asyncio
import logging
import time

from sqlalchemy import func, select, update

from app.models.try_on import TryOn
from app.services.providers import get_provider
from app.services import wakeup
from app.services.try_on import refresh
from app.utils.cache import get_cache
from app.utils.database import SessionLocal

log = logging.getLogger(__name__)

PAUSE_SECONDS = 2.0
HOUSEKEEPING_SECONDS = 600
BATCH = 200


async def run_once() -> int:
    """One pass over the unfinished jobs. Returns how many were looked at."""
    cache = get_cache()
    provider = get_provider()
    with SessionLocal() as db:
        jobs = db.execute(
            select(TryOn).where(TryOn.status == "pending").order_by(TryOn.created_at).limit(BATCH)
        ).scalars().all()
        for job in jobs:
            try:
                await refresh(db, cache, provider, job)
            except Exception:
                db.rollback()
                log.exception("worker: try-on %s could not be refreshed", job.id)
        return len(jobs)


def anonymise_expired() -> int:
    """After 23 hours a job may no longer be linked to the person who made it."""
    with SessionLocal() as db:
        rows = db.execute(
            update(TryOn)
            .where(TryOn.expires_at <= func.now(), TryOn.customer_id.is_not(None))
            .values(
                customer_id=None, idempotency_key=TryOn.id, result_url=None, provider_job_id=None, provider_person_id=None
            )
            .returning(TryOn.id)
        ).all()
        db.commit()
        return len(rows)


async def housekeeping() -> None:
    try:
        await get_cache().sweep()
        count = await asyncio.to_thread(anonymise_expired)
        if count:
            log.info("worker: anonymised %d expired try-ons", count)
    except Exception:
        log.exception("worker: housekeeping failed")


async def _busy_spell(pause: float) -> None:
    """Checks every `pause` seconds until no try-on is pending."""
    while True:
        try:
            pending = await run_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("worker pass failed")
            pending = 1  # Try again after the pause
        if pending == 0:
            return
        await asyncio.sleep(pause)


async def finish_jobs(pause: float = PAUSE_SECONDS) -> None:
    """Runs until cancelled. Sleeps (no database queries) while nothing is running."""
    log.info("try-on worker started")
    last_housekeeping = float("-inf")
    first = True
    while True:
        if not first:
            await wakeup.wait()  # Idle: no queries until a try-on starts
        first = False
        await _busy_spell(pause)
        if time.monotonic() - last_housekeeping > HOUSEKEEPING_SECONDS:
            await housekeeping()
            last_housekeeping = time.monotonic()
