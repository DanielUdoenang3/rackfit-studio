"""
The whole life of a photo try-on.

Only signed-in customers can use it, because every try-on costs a credit.

1. The browser sends the photo, the variant, consent and a random idempotency key. To try another
   piece on the same photo it sends `previous_try_on_id` instead of the photo: Clothsy still has
   the upload (for 24 hours), so we never need to keep a photo ourselves.
2. We check everything, clean the photo, claim the key, count the try, upload the photo and
   the garment picture to Clothsy and start the job. We answer at once with a pending job.
3. The browser asks about the job every 2.5 seconds; the background worker also moves jobs
   along when nobody is watching. Each refresh may ask Clothsy (at most every 2 seconds).
4. When ready, the browser loads the picture from us. We stream it from Clothsy unchanged.
5. The shopper can remove their results at any time. We then forget their jobs.

The ten rules from the integration guide are marked where they are kept.
"""
import asyncio
import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from fastapi import UploadFile, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.utils.dates import utc
from app.models.try_on import CreditEvent, TryOn
from app.services import quota, wakeup
from app.services.photo import MAX_UPLOAD_BYTES, clean_photo, prepare_garment
from app.services.designs import count_try_on, find_wearable
from app.services.product import DESIGN_PREFIX, Variant, resolve_variant
from app.services.providers.clothsy import ClothsyProvider, ImageIdExpired
from app.services.providers.simulated import SIMULATED_DELAY_SECONDS, render_simulated_picture
from app.utils.cache import Cache
from app.utils.custom_response import success_response
from app.utils.failures import Failure, failure_object
from app.utils.settings import settings

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
CONSENT_VERSION = "2026-12-15"
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

JOB_LIFETIME = timedelta(hours=23)        # Clothsy's links last 24, so never offer a dead one
STOP_WAITING_AFTER = timedelta(minutes=4) # Then report TIMED_OUT
MIN_POLL_SECONDS = 2.0                    # Ask Clothsy about one job at most every 2 seconds
SIMULATED_PERSON = "simulated"
GARMENT_CACHE_SECONDS = 19 * 60 * 60      # Clothsy keeps uploads for 24 hours

IMAGE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Content-Disposition": 'inline; filename="rackfit-ai-preview"',
    "X-Content-Type-Options": "nosniff",
}

_garment_http: Optional[httpx.AsyncClient] = None


def _garment_client() -> httpx.AsyncClient:
    global _garment_http
    if _garment_http is None:
        _garment_http = httpx.AsyncClient(timeout=httpx.Timeout(20.0), follow_redirects=False)
    return _garment_http


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ─── Serialising a job ──────────────────────────────────────────────────────────

def serialize_job(job: TryOn) -> dict:
    """These are the only things the browser may know about a job."""
    now = _now()
    expired = job.expires_at <= now
    job_status = "expired" if expired else job.status
    return {
        "id": job.id,
        "status": job_status,
        "variant_id": job.variant_id,
        "image_url": f"{API_PREFIX}/try-ons/{job.id}/image" if job_status == "ready" else None,
        "simulated": job.simulated,
        "failure": failure_object(job.failure_code) if job_status == "failed" and job.failure_code else None,
        "created_at": utc(job.created_at),
        "expires_at": utc(job.expires_at),
    }


def _job_response(job: TryOn, status_code: int, message: str) -> dict:
    return success_response(status_code=status_code, message=message, data=serialize_job(job))


# ─── Helpers ────────────────────────────────────────────────────────────────────

def _provider_key(customer_id: str, idempotency_key: str) -> str:
    """Clothsy's own idempotency key, made from the customer and the browser's key (Rule 1)."""
    return hashlib.sha256(f"rackfit:{customer_id}:{idempotency_key}".encode()).hexdigest()


def _own(db: Session, customer_id: str, job_id: str) -> TryOn:
    """Rule 4: someone else's job looks exactly like one that does not exist."""
    if not re.fullmatch(r"[0-9a-f-]{36}", job_id or ""):
        raise Failure("NOT_FOUND")
    job = db.get(TryOn, job_id)
    if job is None or job.customer_id != customer_id:
        raise Failure("NOT_FOUND")
    return job


async def _give_back(db: Session, cache: Cache, job_id: str) -> None:
    """Gives a try back exactly once, whoever calls it (request, worker, several tabs)."""
    row = db.execute(
        update(TryOn).where(TryOn.id == job_id, TryOn.refunded.is_(False)).values(refunded=True).returning(TryOn.quota_keys)
    ).first()
    db.commit()
    if row and row[0]:
        await quota.refund(cache, list(row[0]))


def _record_credit(db: Session, job_id: str, change: int, reason: str) -> None:
    db.add(CreditEvent(try_on_id=job_id, change=change, reason=reason))
    db.commit()


async def _garment_image_id(cache: Cache, provider: ClothsyProvider, variant: Variant, fresh: bool = False) -> str:
    """
    One upload serves every shopper. The cache key includes the picture's version, so a new
    picture uploaded by an admin is sent to Clothsy again.
    """
    version = variant.garment_image_version or hashlib.sha1(variant.garment_image_url.encode()).hexdigest()[:16]
    key = f"garment:photo:{variant.colourway_id}:{version}"
    cached = None if fresh else await cache.get(key)
    if cached:
        return cached

    try:
        response = await _garment_client().get(variant.garment_image_url)
        response.raise_for_status()
    except httpx.HTTPError:
        log.error("garment picture for %s could not be downloaded", variant.variant_id)
        raise Failure("PROVIDER_UNAVAILABLE")
    try:
        prepared = await asyncio.to_thread(prepare_garment, response.content)
    except Exception:
        raise Failure("GARMENT_REJECTED")

    image_id = await provider.upload_image(prepared, "garment.jpg", "image/jpeg")
    await cache.set(key, image_id, GARMENT_CACHE_SECONDS)
    return image_id


def _design_variant(db: Session, design_id: str, customer_id: str) -> Variant:
    """A shopper's own tee is worn from its preview picture, like any garment picture."""
    design = find_wearable(db, design_id, customer_id)
    if design is None:
        raise Failure("PRODUCT_UNAVAILABLE")
    return Variant(
        product_slug="design", product_name=design.title, colour_slug=design.id, colour_label="shopper design",
        colourway_id=f"design-{design.id}", garment_image_url=design.preview_url, garment_image_version=design.preview_version,
    )


def _count_design(db: Session, variant: Variant) -> None:
    if variant.product_slug == "design":
        count_try_on(db, variant.colour_slug)


def _previous_photo(db: Session, customer_id: str, job_id: str) -> str:
    """Clothsy's id for the photo of an earlier try-on, if it is this customer's and still valid."""
    job = _own(db, customer_id, job_id)
    if job.expires_at <= _now() or not job.provider_person_id or job.failure_code == "PHOTO_REJECTED":
        raise Failure("INVALID_REQUEST")  # "Choose your photo again."
    # A photo from simulated mode means nothing to Clothsy, and the reverse.
    if job.simulated != (settings.photo_mode == "simulated"):
        raise Failure("INVALID_REQUEST")
    return job.provider_person_id


RUNNING_COUNT_KEY = "tryon:running-count"
RUNNING_COUNT_SECONDS = 5


async def poll_interval(db: Session, cache: Cache) -> float:
    """
    Clothsy allows about 60 status checks a minute for the whole account. Checking one job every
    two seconds uses 30, so ask less often when more jobs are running. The count is cached for
    a few seconds, so polling does not run a COUNT query on every request.
    """
    cached = await cache.get(RUNNING_COUNT_KEY)
    if cached is not None:
        running = int(cached)
    else:
        running = db.execute(
            select(func.count()).select_from(TryOn).where(
                TryOn.status == "pending", TryOn.simulated.is_(False), TryOn.provider_job_id.is_not(None)
            )
        ).scalar_one()
        await cache.set(RUNNING_COUNT_KEY, str(running), RUNNING_COUNT_SECONDS)
    return max(MIN_POLL_SECONDS, running * 60.0 / max(1, settings.CLOTHSY_POLLS_PER_MINUTE))


# ─── Starting a try-on ──────────────────────────────────────────────────────────

async def start_try_on(
    *,
    db: Session,
    cache: Cache,
    provider: Optional[ClothsyProvider],
    customer_id: str,
    client_fp: str,
    photo: Optional[UploadFile],
    previous_try_on_id: Optional[str] = None,
    variant_id: Optional[str],
    idempotency_key: Optional[str],
    adult: Optional[str],
    photo_rights: Optional[str],
    consent_version: Optional[str],
):
    mode = settings.photo_mode
    if mode == "off":
        raise Failure("PROVIDER_NOT_CONFIGURED")

    # ── Check the request ──
    if not idempotency_key or not IDEMPOTENCY_KEY.fullmatch(idempotency_key):
        raise Failure("INVALID_REQUEST")
    if (photo is None) == (not previous_try_on_id):  # Exactly one of the two
        raise Failure("INVALID_REQUEST")
    if adult != "true" or photo_rights != "true" or consent_version != CONSENT_VERSION:
        raise Failure("CONSENT_REQUIRED")
    if variant_id and variant_id.startswith(DESIGN_PREFIX):
        variant = _design_variant(db, variant_id.removeprefix(DESIGN_PREFIX), customer_id)
    else:
        variant = await resolve_variant(db, cache, variant_id)

    # ── Rule 1 (fast path): the same key returns the same job ──
    existing = db.execute(
        select(TryOn).where(TryOn.customer_id == customer_id, TryOn.idempotency_key == idempotency_key)
    ).scalar_one_or_none()
    if existing is not None:
        return _job_response(existing, status.HTTP_202_ACCEPTED, "Try-on already started.")

    # ── Rule 2: redraw the photo, before claiming the key or counting the try ──
    cleaned, person_id = None, None
    if photo is not None:
        raw = await photo.read(MAX_UPLOAD_BYTES + 1)
        cleaned = await asyncio.to_thread(clean_photo, raw)
        del raw
    else:
        person_id = _previous_photo(db, customer_id, previous_try_on_id)

    # ── Rule 1: save the job and claim the key in one step ──
    # The unique (customer_id, idempotency_key) pair means only one caller can win.
    now = _now()
    title = variant.title
    job_id = db.execute(
        insert(TryOn)
        .values(
            customer_id=customer_id,
            idempotency_key=idempotency_key,
            variant_id=variant.variant_id,
            title=title,
            consent_version=consent_version,
            simulated=(mode == "simulated"),
            status="pending",
            quota_keys=[],
            refunded=False,
            created_at=now,
            expires_at=now + JOB_LIFETIME,
        )
        .on_conflict_do_nothing(constraint="uq_try_ons_customer_key")
        .returning(TryOn.id)
    ).scalar_one_or_none()
    db.commit()

    if job_id is None:  # Someone else won the key: read theirs
        winner = db.execute(
            select(TryOn).where(TryOn.customer_id == customer_id, TryOn.idempotency_key == idempotency_key)
        ).scalar_one()
        return _job_response(winner, status.HTTP_202_ACCEPTED, "Try-on already started.")

    # ── Rule 6: count the try ──
    try:
        keys = await quota.take(cache, customer_id, client_fp)
    except Failure:
        db.execute(delete(TryOn).where(TryOn.id == job_id))
        db.commit()
        raise
    db.execute(update(TryOn).where(TryOn.id == job_id).values(quota_keys=keys))
    db.commit()
    wakeup.wake()  # The background worker sleeps until a try-on is running

    # ── Simulated mode never calls Clothsy (Rule 10) ──
    if mode == "simulated":
        db.execute(update(TryOn).where(TryOn.id == job_id).values(provider_person_id=SIMULATED_PERSON))
        db.commit()
        _count_design(db, variant)
        log.info("try-on %s started (simulated) for %s", job_id, variant_id)
        return _job_response(db.get(TryOn, job_id), status.HTTP_202_ACCEPTED, "Try-on started.")

    # ── Start the job at Clothsy ──
    db.commit()
    try:
        garment_id = await _garment_image_id(cache, provider, variant)
        reused = person_id is not None
        if not reused:
            person_id = await provider.upload_image(cleaned, "person.jpg", "image/jpeg")
        try:
            provider_job_id = await provider.start(person_id, garment_id, title, _provider_key(customer_id, idempotency_key))
        except ImageIdExpired:
            # The cached garment upload expired at Clothsy: upload it again and try once more.
            garment_id = await _garment_image_id(cache, provider, variant, fresh=True)
            try:
                provider_job_id = await provider.start(person_id, garment_id, title, _provider_key(customer_id, idempotency_key))
            except ImageIdExpired:
                # The garment is fresh, so it is the earlier photo that Clothsy no longer has.
                raise Failure("INVALID_REQUEST" if reused else "PROVIDER_UNAVAILABLE")
    except Exception as error:
        failure = error if isinstance(error, Failure) else Failure("PROVIDER_UNAVAILABLE")
        if not isinstance(error, Failure):
            log.exception("try-on %s: unexpected error while starting", job_id)
        # Rule 7: nothing was made, so give the try back and free the key, unless the
        # shopper removed their results meanwhile (then the job is gone and nothing is given back).
        still_here = db.execute(delete(TryOn).where(TryOn.id == job_id).returning(TryOn.quota_keys)).first()
        db.commit()
        if still_here is not None:
            await quota.refund(cache, list(still_here[0] or []))
        log.info("try-on %s failed to start: %s", job_id, failure.code)
        raise failure
    finally:
        del cleaned  # Rule 3: the photo only ever lived in memory for this request

    _record_credit(db, job_id, -1, "started")
    updated = db.execute(
        update(TryOn).where(TryOn.id == job_id).values(
            provider_job_id=provider_job_id, provider_person_id=person_id
        ).returning(TryOn.id)
    ).first()
    db.commit()
    if updated is None:
        # Cleared during the upload. It is running and will be charged, so nothing is given back.
        raise Failure("NOT_FOUND")

    _count_design(db, variant)
    log.info("try-on %s started for %s", job_id, variant_id)
    return _job_response(db.get(TryOn, job_id), status.HTTP_202_ACCEPTED, "Try-on started.")


# ─── Moving a job forward ───────────────────────────────────────────────────────

def _finish(db: Session, job_id: str, **values) -> bool:
    """Moves a pending job to ready or failed. Only one caller can do it."""
    row = db.execute(
        update(TryOn)
        .where(TryOn.id == job_id, TryOn.status == "pending")
        .values(finished_at=_now(), **values)
        .returning(TryOn.id)
    ).first()
    db.commit()
    return row is not None


async def refresh(db: Session, cache: Cache, provider: Optional[ClothsyProvider], job: TryOn) -> TryOn:
    """
    The same function serves the browser's requests and the background worker. A short lock on
    each job means any number of tabs and the worker never ask Clothsy twice at once.
    """
    if job.status != "pending":
        return job
    now = _now()

    if job.simulated:
        if (now - job.created_at).total_seconds() >= SIMULATED_DELAY_SECONDS:
            _finish(db, job.id, status="ready")
        db.refresh(job)
        return job

    if job.provider_job_id is None:  # Still starting (the upload is in progress)
        return job

    if now - job.created_at > STOP_WAITING_AFTER:
        # Rule 7: we stopped waiting, but it may still finish and be charged. No refund.
        if _finish(db, job.id, status="failed", failure_code="TIMED_OUT"):
            log.info("try-on %s timed out", job.id)
        db.refresh(job)
        return job

    interval = await poll_interval(db, cache)
    db.commit()  # Never hold a database transaction open while waiting on Clothsy
    if provider is None or not await cache.acquire(f"poll:{job.id}", interval):
        return job

    try:
        result = await provider.check(job.provider_job_id)
    except Failure as failure:
        # Refused or unreachable: leave it pending and ask again later.
        log.info("try-on %s: status check refused (%s)", job.id, failure.code)
        return job

    if result.status == "ready":
        if _finish(db, job.id, status="ready", result_url=result.result_url):
            log.info("try-on %s ready", job.id)
    elif result.status == "failed":
        if _finish(db, job.id, status="failed", failure_code=result.failure_code or "GENERATION_FAILED"):
            # Rule 7: Clothsy returns the credit for a failed job, so give the try back too.
            await _give_back(db, cache, job.id)
            _record_credit(db, job.id, 1, "provider_failed")
            log.info("try-on %s failed: %s", job.id, result.failure_code)
    db.refresh(job)
    return job


async def get_try_on(*, db: Session, cache: Cache, provider: Optional[ClothsyProvider], customer_id: str, job_id: str):
    job = _own(db, customer_id, job_id)
    if job.expires_at > _now():
        job = await refresh(db, cache, provider, job)
    return _job_response(job, status.HTTP_200_OK, "Try-on retrieved successfully.")


async def get_try_on_image(*, db: Session, provider: Optional[ClothsyProvider], customer_id: str, job_id: str):
    """Streams the finished picture without changing it: Clothsy's hidden "made with AI" label must survive."""
    job = _own(db, customer_id, job_id)
    if job.expires_at <= _now():
        raise Failure("EXPIRED")
    if job.status != "ready":
        raise Failure("NOT_FOUND")

    if job.simulated:
        picture = await asyncio.to_thread(render_simulated_picture, job.title)
        return Response(content=picture, media_type="image/png", headers=IMAGE_HEADERS)

    if provider is None or not job.result_url:
        raise Failure("PROVIDER_NOT_CONFIGURED")
    db.commit()  # Release the connection's transaction before the (possibly long) stream
    upstream = await provider.open_result(job.result_url)
    content_type = upstream.headers["content-type"].split(";")[0].strip().lower()
    headers = dict(IMAGE_HEADERS)
    if upstream.headers.get("content-length"):
        headers["Content-Length"] = upstream.headers["content-length"]
    return StreamingResponse(
        upstream.aiter_raw(), media_type=content_type, headers=headers, background=BackgroundTask(upstream.aclose)
    )


# ─── Forgetting results ─────────────────────────────────────────────────────────

async def clear_results(*, db: Session, customer_id: str):
    """
    Deletes every job of this customer. Nothing is given back: a job that is still running
    will be charged, and giving it back would let someone start, clear and repeat (Rule 7).
    """
    cleared = len(db.execute(delete(TryOn).where(TryOn.customer_id == customer_id).returning(TryOn.id)).all())
    db.commit()
    return success_response(status_code=status.HTTP_200_OK, message="Your try-ons were removed.", data={"cleared": cleared})


# ─── Status ─────────────────────────────────────────────────────────────────────

async def get_photo_status(*, cache: Cache, customer_id: Optional[str], client_fp: str):
    """Always 200. With mode "off" the site hides the camera and points people to the avatar."""
    mode = settings.photo_mode
    remaining = 0 if mode == "off" else await quota.remaining(cache, customer_id, client_fp)
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Photo try-on status retrieved successfully.",
        data={"mode": mode, "remaining": remaining, "sign_in_required": customer_id is None},
    )
