"""
Closes orders nobody paid for, so their stock goes back on sale.

Before cancelling, it asks Paystack whether the money arrived after all: that covers a shopper who
closed the page, combined with a webhook that never reached us.

Like the try-on worker it sleeps, sending no database queries, until there is something to do:
the moment the next unpaid order's hold ends. A serverless database can therefore scale to zero.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select, update

from app.models.commerce import Order
from app.services import order_wakeup, paystack
from app.services.orders import LONGEST_HOLD, after_settle, cancel_unpaid, load_order, product_slugs, settle
from app.services.product import invalidate_catalogue
from app.utils.cache import get_cache
from app.utils.database import SessionLocal

log = logging.getLogger(__name__)

BATCH = 50
ASK_AGAIN = timedelta(minutes=5)
RETRY_SECONDS = 60


def _postpone(db, order_id: str) -> None:
    db.execute(
        update(Order).where(Order.id == order_id, Order.status == "processing")
        .values(hold_expires_at=datetime.now(timezone.utc) + ASK_AGAIN)
    )
    db.commit()


async def close_order(db, order_id: str) -> None:
    order = load_order(db, order_id)
    references = [p.reference for p in order.payments if p.status != "success" and p.authorization_url]
    too_old = datetime.now(timezone.utc) - order.created_at > LONGEST_HOLD
    db.commit()

    if paystack.is_configured():
        for reference in references:
            try:
                result = await paystack.check(reference)
            except paystack.PaystackError:
                if not too_old:  # Not known yet. Never cancel a paid order because of an outage
                    return _postpone(db, order_id)
                continue
            order, paid_now = settle(db, reference, result)
            await after_settle(get_cache(), order, paid_now)
            if order.status != "processing":
                return None
            if result.state == "open" and not too_old:  # A bank transfer on its way
                return _postpone(db, order_id)

    order = cancel_unpaid(db, order_id, "unpaid")
    if order is not None:
        log.info("order %s cancelled: not paid in time", order.order_number)
        await invalidate_catalogue(get_cache(), *product_slugs(order))
    return None


async def run_once() -> Optional[float]:
    """Closes every order whose hold has ended. Returns the seconds until the next one, or None."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        due = db.execute(
            select(Order.id).where(Order.status == "processing", Order.hold_expires_at <= now)
            .order_by(Order.hold_expires_at).limit(BATCH)
        ).scalars().all()
        db.commit()
        for order_id in due:
            try:
                await close_order(db, order_id)
            except Exception:
                db.rollback()
                log.exception("order worker: an order could not be closed")
                _postpone(db, order_id)
        upcoming = db.execute(select(func.min(Order.hold_expires_at)).where(Order.status == "processing")).scalar_one()
        db.commit()
    if upcoming is None:
        return None
    return max(1.0, (upcoming - datetime.now(timezone.utc)).total_seconds() + 1)


async def close_unpaid_orders() -> None:
    """Runs until cancelled."""
    log.info("order worker started")
    while True:
        try:
            pause = await run_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("order worker pass failed")
            pause = RETRY_SECONDS
        await order_wakeup.wait(pause)
