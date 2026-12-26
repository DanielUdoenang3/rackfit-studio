from datetime import date
from typing import Optional

from fastapi import Depends, Query
from sqlalchemy.orm import Session

from app.models.admin import Admin
from app.services import get_current_admin
from app.services.admin.try_on import clothsy_account, list_try_ons, try_on_stats
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db


async def list_try_ons_controller(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Optional[str] = Query(None, description="pending, ready or failed"),
    variant_id: Optional[str] = Query(None, description="e.g. halo-bomber.lilac"),
    date_from: Optional[date] = Query(None, description="YYYY-MM-DD (UTC)"),
    date_to: Optional[date] = Query(None, description="YYYY-MM-DD (UTC), inclusive"),
    db: Session = Depends(get_db),
    _: Admin = Depends(get_current_admin),
):
    return await list_try_ons(
        db=db, page=page, page_size=page_size, status_filter=status,
        variant_id=variant_id, date_from=date_from, date_to=date_to,
    )


async def try_on_stats_controller(
    days: int = Query(7, ge=1, le=90),
    db: Session = Depends(get_db),
    cache: Cache = Depends(get_cache),
    _: Admin = Depends(get_current_admin),
):
    return await try_on_stats(db=db, cache=cache, days=days)


async def clothsy_account_controller(cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)):
    return await clothsy_account(cache=cache)
