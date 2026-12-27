"""Admin: orders and customers. Emails go out when an order is delivered, never for an unpaid one."""
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models.commerce import ORDER_STATUSES, Order
from app.models.customer import Customer
from app.schema.commerce import RecordRefund, UpdateOrder
from app.services import email as mail
from app.services import stock
from app.services.customer.profile import serialize_customer
from app.services.orders import load_order, order_lines, product_slugs, serialize_order
from app.services.product import invalidate_catalogue
from app.utils.cache import Cache
from app.utils.custom_response import error_response, success_response
from app.utils.dates import utc

log = logging.getLogger(__name__)

# What an admin may do. Only Paystack can move an order to paid.
NEXT = {
    "processing": ("cancelled",),
    "paid": ("shipped", "cancelled"),
    "shipped": ("delivered", "cancelled"),
    "delivered": (),
    "cancelled": (),
}


def _admin_order(order: Order) -> dict:
    return {
        **serialize_order(order),
        "customer": {"id": order.customer.id, "name": order.customer.name, "email": order.customer.email, "phone": order.customer.phone},
        "attention": order.attention,
        "admin_note": order.admin_note,
        "refund_note": order.refund_note,
        "next_statuses": list(NEXT[order.status]),
        "payments": [{
            "reference": p.reference, "status": p.status, "amount": float(p.amount), "currency": p.currency,
            "channel": p.channel, "gateway_response": p.gateway_response, "paystack_id": p.paystack_id,
            "created_at": utc(p.created_at), "paid_at": utc(p.paid_at),
        } for p in order.payments],
    }


def _reply(order: Order, message: str):
    return success_response(status_code=status.HTTP_200_OK, message=message, data=_admin_order(order))


def _locked(db: Session, order_id: str) -> Order:
    order = load_order(db, order_id, lock=True)
    if order is None:
        db.rollback()
        error_response(status_code=status.HTTP_404_NOT_FOUND, message="Order not found.")
    return order


def _pages(page: int, page_size: int, total: int) -> dict:
    return {"page": page, "page_size": page_size, "total": total, "total_pages": (total + page_size - 1) // page_size}


def _like(text: str) -> str:
    escaped = text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def list_all_orders(
    db: Session, page: int, page_size: int, status_filter: Optional[str], search: Optional[str], needs_attention: Optional[bool]
):
    where = []
    if status_filter:
        if status_filter not in ORDER_STATUSES:
            return error_response(status_code=status.HTTP_400_BAD_REQUEST, message=f"status must be one of: {', '.join(ORDER_STATUSES)}.")
        where.append(Order.status == status_filter)
    if search:
        like = _like(search)
        where.append(or_(Order.order_number.ilike(like), Customer.email.ilike(like), Customer.name.ilike(like)))
    if needs_attention is not None:
        where.append(Order.attention.is_not(None) if needs_attention else Order.attention.is_(None))
    total = db.execute(select(func.count()).select_from(Order).join(Customer).where(*where)).scalar_one()
    orders = db.execute(
        select(Order).join(Customer).options(selectinload(Order.items), selectinload(Order.payments), selectinload(Order.customer))
        .where(*where).order_by(Order.created_at.desc(), Order.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).scalars().all()
    counts = dict(db.execute(select(Order.status, func.count()).group_by(Order.status)).all())
    return success_response(
        status_code=status.HTTP_200_OK, message="Orders retrieved successfully.",
        data={
            "orders": [_admin_order(o) for o in orders], "pagination": _pages(page, page_size, total),
            "counts": {s: counts.get(s, 0) for s in ORDER_STATUSES},
        },
    )


async def get_any_order(order_id: str, db: Session):
    order = load_order(db, order_id)
    if order is None:
        return error_response(status_code=status.HTTP_404_NOT_FOUND, message="Order not found.")
    return _reply(order, "Order retrieved successfully.")


async def update_order(order_id: str, data: UpdateOrder, db: Session, cache: Cache):
    order = _locked(db, order_id)
    old, new, now = order.status, data.status, datetime.now(timezone.utc)
    if new and new != old:  # Sending the current status again changes nothing
        if new not in NEXT[old]:
            db.rollback()
            allowed = " or ".join(NEXT[old]) or "nothing else"
            return error_response(
                status_code=status.HTTP_409_CONFLICT, message=f"A {old} order can become {allowed}, not {new}.", data={"code": "WRONG_STATUS"}
            )
        order.status = new
        setattr(order, f"{new}_at", now)
        if new == "cancelled":
            order.cancel_reason = "admin"
            if data.restock if data.restock is not None else old != "shipped":
                stock.put_back(db, order_lines(order))
            if order.paid_at and not order.refunded_at:
                order.attention = "Cancelled after payment. Refund the customer, then record it here."
    if "admin_note" in data.model_fields_set:
        order.admin_note = data.admin_note or None
    if data.attention_resolved:
        order.attention = None
    db.commit()

    if new and new != old:
        log.info("order %s: %s to %s", order.order_number, old, new)
        if new == "delivered":
            mail.send_order_delivered(serialize_order(order), order.customer.email, order.customer.public_name)
        if new == "cancelled":
            await invalidate_catalogue(cache, *product_slugs(order))
    return _reply(order, "Order updated successfully.")


async def record_refund(order_id: str, data: RecordRefund, db: Session):
    """Writes down a refund already made by hand in Paystack. It moves no money."""
    order = _locked(db, order_id)
    received = sum(p.amount for p in order.payments if p.status == "success")
    amount = data.amount or order.total
    problem = None
    if not received:
        problem = "This order was never paid, so there is nothing to refund."
    elif order.refunded_at:
        problem = "A refund is already recorded for this order."
    elif amount > received:
        problem = f"That is more than the customer paid (₦{received:,.2f})."
    if problem:
        db.rollback()
        return error_response(status_code=status.HTTP_409_CONFLICT, message=problem)
    order.refunded_at, order.refund_amount, order.refund_note = datetime.now(timezone.utc), amount, data.note
    order.attention = None
    db.commit()
    log.info("order %s: refund recorded", order.order_number)
    return _reply(order, "Refund recorded.")


# ─── Customers ──────────────────────────────────────────────────────────────────

async def list_customers(db: Session, page: int, page_size: int, search: Optional[str]):
    """Never includes saved measurements: those are the customer's own."""
    where = []
    if search:
        like = _like(search)
        where.append(or_(Customer.email.ilike(like), Customer.name.ilike(like), Customer.phone.ilike(like)))
    total = db.execute(select(func.count()).select_from(Customer).where(*where)).scalar_one()
    paid = (
        select(Order.customer_id, func.count().label("orders"), func.sum(Order.total).label("spent"))
        .where(Order.paid_at.is_not(None), Order.status != "cancelled").group_by(Order.customer_id).subquery()
    )
    rows = db.execute(
        select(Customer, paid.c.orders, paid.c.spent).outerjoin(paid, paid.c.customer_id == Customer.id)
        .where(*where).order_by(Customer.created_at.desc(), Customer.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return success_response(
        status_code=status.HTTP_200_OK, message="Customers retrieved successfully.",
        data={
            "customers": [
                {**serialize_customer(c), "last_login": utc(c.last_login), "paid_orders": orders or 0, "total_spent": float(spent or 0)}
                for c, orders, spent in rows
            ],
            "pagination": _pages(page, page_size, total),
        },
    )
