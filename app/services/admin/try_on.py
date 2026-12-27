"""
Admin view of photo try-ons: a list, daily statistics, credits used, and Clothsy's balance.
Nothing here can identify a shopper: no customer ids, photos or addresses are shown.
"""
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from fastapi import status
from sqlalchemy import Date, case, cast, func, select
from sqlalchemy.orm import Session

from app.utils.dates import utc
from app.models.try_on import CreditEvent, TryOn
from app.services.providers import get_provider
from app.utils.cache import Cache, get_or_set
from app.utils.custom_response import error_response, success_response
from app.utils.failures import Failure
from app.utils.settings import settings

TARGET_SECONDS = 45  # Product requirement: three quarters finish within 45 seconds
STATS_CACHE_SECONDS = 60     # The statistics are heavy aggregates; a minute's delay is fine
ACCOUNT_CACHE_SECONDS = 30   # Clothsy's balance


def _admin_job(job: TryOn, now: datetime) -> dict:
    job_status = "expired" if job.expires_at <= now and job.status == "ready" else job.status
    duration = (job.finished_at - job.created_at).total_seconds() if job.finished_at else None
    return {
        "id": job.id,
        "variant_id": job.variant_id,
        "title": job.title,
        "status": job_status,
        "failure_code": job.failure_code,
        "simulated": job.simulated,
        "refunded": job.refunded,
        "created_at": utc(job.created_at),
        "finished_at": utc(job.finished_at),
        "duration_seconds": round(duration, 1) if duration is not None else None,
    }


async def list_try_ons(
    db: Session,
    page: int = 1,
    page_size: int = 20,
    status_filter: Optional[str] = None,
    variant_id: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    query = db.query(TryOn)
    if status_filter:
        if status_filter not in ("pending", "ready", "failed"):
            return error_response(status_code=status.HTTP_400_BAD_REQUEST, message="status must be pending, ready or failed.")
        query = query.filter(TryOn.status == status_filter)
    if variant_id:
        query = query.filter(TryOn.variant_id == variant_id)
    if date_from:
        query = query.filter(TryOn.created_at >= datetime.combine(date_from, time.min, timezone.utc))
    if date_to:
        query = query.filter(TryOn.created_at < datetime.combine(date_to + timedelta(days=1), time.min, timezone.utc))

    total = query.count()
    jobs = query.order_by(TryOn.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    now = datetime.now(timezone.utc)
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Try-ons retrieved successfully.",
        data={
            "try_ons": [_admin_job(j, now) for j in jobs],
            "pagination": {"page": page, "page_size": page_size, "total": total, "total_pages": (total + page_size - 1) // page_size},
        },
    )


async def try_on_stats(db: Session, cache: Cache, days: int = 7):
    days = min(max(1, days), 90)

    async def load():
        return await _compute_stats(db, cache, days)

    data = await get_or_set(cache, f"admin:stats:v1:{days}", STATS_CACHE_SECONDS, load)
    # Today's site-wide usage is a live counter: never served from the statistics cache.
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    data["today"] = {
        "global_used": await cache.read_counter(f"quota:global:{today}"),
        "global_limit": settings.TRYON_GLOBAL_DAILY_LIMIT,
        "mode": settings.photo_mode,
    }
    return success_response(
        status_code=status.HTTP_200_OK, message="Try-on statistics retrieved successfully.", data=data
    )


async def _compute_stats(db: Session, cache: Cache, days: int) -> dict:
    today = datetime.now(timezone.utc).date()
    start = datetime.combine(today - timedelta(days=days - 1), time.min, timezone.utc)

    day = cast(func.timezone("UTC", TryOn.created_at), Date)
    rows = db.execute(
        select(
            day.label("day"),
            func.count().label("started"),
            func.count().filter(TryOn.status == "ready").label("ready"),
            func.count().filter(TryOn.status == "failed").label("failed"),
            func.count().filter(TryOn.failure_code == "TIMED_OUT").label("timed_out"),
            func.count().filter(TryOn.status == "pending").label("pending"),
            func.count().filter(TryOn.simulated.is_(True)).label("simulated"),
        )
        .where(TryOn.created_at >= start)
        .group_by(day)
    ).all()
    by_day = {r.day: r for r in rows}

    credit_day = cast(func.timezone("UTC", CreditEvent.created_at), Date)
    credit_rows = db.execute(
        select(
            credit_day.label("day"),
            func.sum(case((CreditEvent.change < 0, 1), else_=0)).label("spent"),
            func.sum(case((CreditEvent.change > 0, 1), else_=0)).label("returned"),
        )
        .where(CreditEvent.created_at >= start)
        .group_by(credit_day)
    ).all()
    credits = {r.day: r for r in credit_rows}

    series = []
    for offset in range(days):
        d = today - timedelta(days=days - 1 - offset)
        r, c = by_day.get(d), credits.get(d)
        spent, returned = (int(c.spent or 0), int(c.returned or 0)) if c else (0, 0)
        series.append({
            "date": d.isoformat(),
            "started": r.started if r else 0,
            "ready": r.ready if r else 0,
            "failed": r.failed if r else 0,
            "timed_out": r.timed_out if r else 0,
            "pending": r.pending if r else 0,
            "simulated": r.simulated if r else 0,
            "credits_spent": spent,
            "credits_returned": returned,
            "credits_used": spent - returned,
        })

    durations = db.execute(
        select(
            func.count().label("finished"),
            func.count().filter(TryOn.finished_at - TryOn.created_at <= timedelta(seconds=TARGET_SECONDS)).label("fast"),
            func.avg(func.extract("epoch", TryOn.finished_at - TryOn.created_at)).label("avg"),
        ).where(TryOn.created_at >= start, TryOn.status == "ready", TryOn.simulated.is_(False))
    ).one()

    failures = db.execute(
        select(TryOn.failure_code, func.count()).where(TryOn.created_at >= start, TryOn.status == "failed")
        .group_by(TryOn.failure_code)
    ).all()

    totals = {k: sum(s[k] for s in series) for k in ("started", "ready", "failed", "timed_out", "credits_spent", "credits_returned", "credits_used")}

    return {
        "days": days,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "series": series,
        "totals": totals,
        "failures_by_code": {code or "UNKNOWN": count for code, count in failures},
        "speed": {
            "finished": durations.finished,
            "average_seconds": round(float(durations.avg), 1) if durations.avg is not None else None,
            "within_target_share": round(durations.fast / durations.finished, 3) if durations.finished else None,
            "target_seconds": TARGET_SECONDS,
        },
    }


async def clothsy_account(cache: Cache):
    provider = get_provider()
    if provider is None:
        return success_response(
            status_code=status.HTTP_200_OK,
            message="Clothsy is not connected.",
            data={"mode": settings.photo_mode, "connected": False, "credits": None, "scope": None},
        )

    async def load():
        account = await provider.account()
        return {
            "mode": settings.photo_mode, "connected": True,
            "credits": account.get("credits"), "scope": account.get("scope"),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }

    try:
        data = await get_or_set(cache, "admin:clothsy-account:v1", ACCOUNT_CACHE_SECONDS, load)
    except Failure as failure:  # Errors are never cached
        return error_response(
            status_code=status.HTTP_502_BAD_GATEWAY,
            message="Could not read the Clothsy account.",
            data={"code": failure.code},
        )
    return success_response(status_code=status.HTTP_200_OK, message="Clothsy account retrieved successfully.", data=data)
