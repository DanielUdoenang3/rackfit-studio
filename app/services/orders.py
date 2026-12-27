"""
The life of an order.

    processing ──paid through Paystack──> paid ──> shipped ──> delivered
        └────────────── cancelled <────────┴─────────┘

1. Checkout copies the cart into an order, takes the stock and starts a Paystack payment. The
   order is `processing`: placed, not paid.
2. The payment is confirmed by Paystack's webhook, by the shop asking after the shopper returns,
   or by the background worker. All three call settle(), and only the first one changes anything,
   so an order is paid once and its confirmation email is sent once.
3. An order nobody pays for is cancelled when its hold ends, and its stock goes back on sale.
4. No email is ever sent for an order that has not been paid.

IMPORTANT: database rows are locked here (FOR UPDATE). Never `await` between taking a lock and
the commit: every request shares one thread, so another request waiting for the same row would
stop the whole server.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Optional, Tuple

from fastapi import status
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, selectinload

from app.models.commerce import CartItem, Order, OrderItem, Payment
from app.models.customer import Customer
from app.schema.commerce import CreateOrder
from app.services import email as mail
from app.services import order_wakeup, paystack, stock
from app.services.customer.cart import CURRENCY, read_cart, serialize_line
from app.services.paystack import PaymentResult, PaystackError
from app.services.product import invalidate_catalogue
from app.services.shop_settings import read_settings
from app.utils.cache import Cache
from app.utils.custom_response import error_response, success_response
from app.utils.dates import utc
from app.utils.rate_limit import limit
from app.utils.settings import settings

log = logging.getLogger(__name__)

# No 0, 1, I, L, O or U: order numbers get read out over the phone
_LETTERS = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
LONGEST_HOLD = timedelta(hours=24)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hold() -> datetime:
    return _now() + timedelta(minutes=settings.ORDER_HOLD_MINUTES)


# ─── Serialising ────────────────────────────────────────────────────────────────

def serialize_order(order: Order) -> dict:
    return {
        "id": order.id,
        "order_number": order.order_number,
        "status": order.status,
        "is_paid": order.paid_at is not None,
        "items": [{
            "product_id": i.product_id, "product_name": i.product_name,
            "colour_id": i.colour_id, "colour_label": i.colour_label,
            "size_id": i.size_id, "size_label": i.size_label,
            "picture_url": i.picture_url, "unit_price": float(i.unit_price),
            "quantity": i.quantity, "line_total": float(i.unit_price * i.quantity),
        } for i in order.items],
        "currency": order.currency,
        "subtotal": float(order.subtotal),
        "delivery_fee": float(order.delivery_fee),
        "total": float(order.total),
        "delivery_address": order.delivery_address,
        "customer_note": order.customer_note,
        "pay_before": utc(order.hold_expires_at) if order.status == "processing" else None,
        "cancel_reason": order.cancel_reason,
        "refunded": order.refunded_at is not None,
        "refund_amount": float(order.refund_amount) if order.refund_amount is not None else None,
        "created_at": utc(order.created_at),
        "paid_at": utc(order.paid_at),
        "shipped_at": utc(order.shipped_at),
        "delivered_at": utc(order.delivered_at),
        "cancelled_at": utc(order.cancelled_at),
        "refunded_at": utc(order.refunded_at),
    }


def _payment_link(payment: Optional[Payment]) -> Optional[dict]:
    if payment is None or not payment.authorization_url:
        return None
    return {"reference": payment.reference, "authorization_url": payment.authorization_url, "access_code": payment.access_code}


# ─── Reading and locking ────────────────────────────────────────────────────────

def load_order(db: Session, order_id: str, lock: bool = False) -> Optional[Order]:
    if lock:  # The order row alone; its lines never change
        db.execute(select(Order.id).where(Order.id == order_id).with_for_update())
    return db.execute(
        select(Order).options(selectinload(Order.items), selectinload(Order.payments), selectinload(Order.customer))
        .where(Order.id == order_id).execution_options(populate_existing=True)
    ).scalar_one_or_none()


def order_lines(order: Order) -> List[stock.Line]:
    return [(i.colourway_id, i.size_id, i.quantity) for i in order.items]


def product_slugs(order: Order) -> set:
    return {i.product_id for i in order.items}


def _own_order(db: Session, order_id: str, customer: Customer, lock: bool = False) -> Order:
    order = load_order(db, order_id, lock)
    if order is None or order.customer_id != customer.id:
        db.rollback()
        error_response(status_code=status.HTTP_404_NOT_FOUND, message="Order not found.")
    return order


# ─── Checkout ───────────────────────────────────────────────────────────────────

def _refuse(db: Session, message: str, code: str, **data):
    db.rollback()
    error_response(status_code=status.HTTP_409_CONFLICT, message=message, data={"code": code, **data})


def _new_payment(order: Order) -> Payment:
    return Payment(
        reference=f"{order.order_number}-{secrets.token_hex(5)}", amount=order.total, currency=order.currency, status="pending",
    )


def _by_key(db: Session, customer: Customer, key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    return db.execute(
        select(Order.id).where(Order.customer_id == customer.id, Order.idempotency_key == key)
    ).scalar_one_or_none()


def _place(db: Session, customer: Customer, data: CreateOrder) -> Tuple[str, bool]:
    """Cart to order, in one transaction. Returns (order id, whether it is new)."""
    # One checkout at a time for each customer: a double click cannot make two orders.
    db.execute(select(Customer.id).where(Customer.id == customer.id).with_for_update())
    existing = _by_key(db, customer, data.idempotency_key)
    if existing:
        db.rollback()
        return existing, False

    lines = read_cart(db, customer.id)
    if not lines:
        _refuse(db, "Your cart is empty.", "CART_EMPTY")
    if any(line.problem for line in lines):
        _refuse(db, "Something in your cart has changed. Check it and try again.", "CART_CHANGED",
                items=[serialize_line(line) for line in lines if line.problem])
    fee = read_settings(db).delivery_fee
    if fee is None:
        db.rollback()
        error_response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                       message="Checkout is not open yet. The delivery fee has not been set.", data={"code": "CHECKOUT_CLOSED"})

    subtotal = sum((line.total for line in lines), Decimal(0))
    total = subtotal + fee
    if data.expected_total is not None and data.expected_total != total:
        _refuse(db, "The total has changed. Check your cart and try again.", "PRICE_CHANGED", total=float(total))

    short = stock.take(db, [(line.colourway.id, line.size_id, line.quantity) for line in lines])
    if short:  # Someone bought it in the last moment
        name = next(line.colourway.product.name for line in lines if (line.colourway.id, line.size_id) == short)
        _refuse(db, f"{name} has just sold out in your size.", "SOLD_OUT")

    address = data.address.model_dump()
    order = Order(
        order_number=f"RF-{_now():%y%m%d}-" + "".join(secrets.choice(_LETTERS) for _ in range(6)),
        customer_id=customer.id, idempotency_key=data.idempotency_key, status="processing", currency=CURRENCY,
        subtotal=subtotal, delivery_fee=fee, total=total, delivery_address=address,
        customer_note=data.note or None, hold_expires_at=_hold(),
        items=[OrderItem(
            position=position, colourway_id=line.colourway.id,
            product_id=line.colourway.product.slug, product_name=line.colourway.product.name,
            colour_id=line.colourway.slug, colour_label=line.colourway.label,
            size_id=line.size_id, size_label=line.size_label,
            picture_url=line.colourway.picture_url or line.colourway.garment_image_url,
            unit_price=line.unit_price, quantity=line.quantity,
        ) for position, line in enumerate(lines)],
    )
    order.payments.append(_new_payment(order))
    db.add(order)
    db.execute(delete(CartItem).where(CartItem.customer_id == customer.id))
    if data.save_address:
        db.execute(update(Customer).where(Customer.id == customer.id).values(default_address=address))
    db.commit()
    return order.id, True


async def _start_payment(db: Session, order: Order, payment: Payment, email: str) -> bool:
    """Asks Paystack for a payment page. False when Paystack is down: the order can be paid later."""
    db.commit()  # Never hold a transaction open while waiting on Paystack
    try:
        link = await paystack.start(
            email=email, amount=payment.amount, reference=payment.reference,
            metadata={"order_id": order.id, "order_number": order.order_number},
        )
    except PaystackError:
        return False
    payment.authorization_url, payment.access_code = link.authorization_url, link.access_code
    db.commit()
    return True


def _require_paystack():
    if not paystack.is_configured():
        error_response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, message="Payments are not connected yet.",
                       data={"code": "PAYMENTS_NOT_CONFIGURED"})


async def create_order(data: CreateOrder, db: Session, cache: Cache, customer: Customer):
    _require_paystack()
    email = customer.email
    await limit(cache, f"checkout:{customer.id}", 20, 3600, "Too many orders started. Please wait a while and try again.")
    order_id, is_new = _place(db, customer, data)
    order = load_order(db, order_id)
    if is_new:
        log.info("order %s placed", order.order_number)
        await invalidate_catalogue(cache, *product_slugs(order))
        order_wakeup.wake()
    payment = order.payments[-1]
    message = "Order placed. Continue to payment."
    if order.status == "processing" and payment.status == "pending" and not payment.authorization_url:
        if not await _start_payment(db, order, payment, email):
            message = "Order placed, but the payment page did not open. Try paying again from your order."
    return success_response(
        status_code=status.HTTP_201_CREATED, message=message,
        data={"order": serialize_order(order), "payment": _payment_link(payment) if order.status == "processing" else None},
    )


# ─── Settling a payment ─────────────────────────────────────────────────────────

def settle(db: Session, reference: str, result: PaymentResult) -> Tuple[Optional[Order], bool]:
    """
    Records what Paystack said about a payment. Returns (order, whether this call made it paid).
    Safe to call any number of times, from anywhere. No awaits: it holds a lock.
    """
    order_id = db.execute(select(Payment.order_id).where(Payment.reference == reference)).scalar_one_or_none()
    if order_id is None:
        return None, False
    order = load_order(db, order_id, lock=True)
    payment = next(p for p in order.payments if p.reference == reference)

    if payment.status == "success" or result.state not in ("success", "failed"):
        db.commit()
        return order, False

    payment.paystack_id, payment.channel = result.paystack_id, result.channel
    payment.gateway_response = result.gateway_response
    if result.state == "failed":
        payment.status = "failed"
        db.commit()
        return order, False

    now = _now()
    payment.status, payment.paid_at = "success", result.paid_at or now
    paid_now = False
    if result.currency != payment.currency or result.amount < payment.amount:
        order.attention = (
            f"Paystack received {result.currency} {result.amount:,.2f} but {payment.currency} {payment.amount:,.2f} was due "
            f"(reference {reference}). The order was not marked as paid."
        )
    elif order.status == "processing":
        paid_now = True
    elif order.status == "cancelled" and order.cancel_reason == "unpaid" and order.paid_at is None:
        # Paid just after the hold ended. Honour it if the pieces are still there.
        attempt = db.begin_nested()
        if stock.take(db, order_lines(order)) is None:
            attempt.commit()
            order.cancelled_at = order.cancel_reason = None
            paid_now = True
        else:
            attempt.rollback()
            order.attention = f"Paid after the order was cancelled, and the pieces have sold out. Refund reference {reference}."
    elif order.status == "cancelled":
        order.attention = f"Paid after the order was cancelled. Refund reference {reference}."
    else:
        order.attention = f"Paid twice. Refund the second payment, reference {reference}."

    if paid_now:
        order.status, order.paid_at = "paid", payment.paid_at
    db.commit()
    if order.attention:
        log.warning("order %s needs attention", order.order_number)
    return order, paid_now


async def after_settle(cache: Cache, order: Order, paid_now: bool) -> None:
    """The follow-up to settle(), once its lock is gone. The only place that confirms an order by email."""
    if paid_now:
        log.info("order %s paid", order.order_number)
        mail.send_order_paid(serialize_order(order), order.customer.email, order.customer.public_name)
        await invalidate_catalogue(cache, *product_slugs(order))


async def verify_payment(reference: str, db: Session, cache: Cache, customer: Customer):
    """The shopper is back from Paystack: ask Paystack, never trust the address bar."""
    order_id = db.execute(
        select(Order.id).join(Payment).where(Payment.reference == reference, Order.customer_id == customer.id)
    ).scalar_one_or_none()
    if order_id is None:
        return error_response(status_code=status.HTTP_404_NOT_FOUND, message="Payment not found.")
    order = load_order(db, order_id)
    payment = next(p for p in order.payments if p.reference == reference)
    state = "success" if payment.status == "success" else None
    if state is None:
        _require_paystack()
        db.commit()
        try:
            result = await paystack.check(reference)
        except PaystackError:
            return error_response(
                status_code=status.HTTP_502_BAD_GATEWAY, message="We could not reach Paystack. Try again in a moment.",
                data={"code": "PAYSTACK_UNAVAILABLE", "order_id": order_id},
            )
        order, paid_now = settle(db, reference, result)
        await after_settle(cache, order, paid_now)
        state = {"success": "success", "failed": "failed"}.get(result.state, "pending")
    messages = {
        "success": "Payment received. Thank you!" if order.status != "cancelled" and order.paid_at
        else "We received your payment, but there is a problem with this order. We will contact you.",
        "failed": "The payment did not go through. You can try again from your order.",
        "pending": "We have not received the payment yet.",
    }
    return success_response(
        status_code=status.HTTP_200_OK, message=messages[state], data={"payment_status": state, "order": serialize_order(order)}
    )


async def handle_webhook(body: bytes, signature: Optional[str], event: dict, db: Session, cache: Cache):
    if not paystack.signature_is_valid(body, signature):
        return error_response(status_code=status.HTTP_401_UNAUTHORIZED, message="Invalid signature.")
    if event.get("event") in ("charge.success", "charge.failed") and isinstance(event.get("data"), dict):
        try:
            result = paystack.read_result(event["data"])
        except PaystackError:
            log.error("paystack webhook could not be read")
            return error_response(status_code=status.HTTP_400_BAD_REQUEST, message="Unreadable event.")
        order, paid_now = settle(db, result.reference, result)
        if order is not None:
            await after_settle(cache, order, paid_now)
    # Anything else signed by Paystack is acknowledged, so it is not sent again and again.
    return success_response(status_code=status.HTTP_200_OK, message="Received.")


# ─── The customer's orders ──────────────────────────────────────────────────────

async def list_orders(db: Session, customer: Customer, page: int, page_size: int):
    mine = Order.customer_id == customer.id
    total = db.execute(select(func.count()).select_from(Order).where(mine)).scalar_one()
    orders = db.execute(
        select(Order).options(selectinload(Order.items)).where(mine)
        .order_by(Order.created_at.desc(), Order.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).scalars().all()
    return success_response(
        status_code=status.HTTP_200_OK, message="Orders retrieved successfully.",
        data={"orders": [serialize_order(o) for o in orders],
              "pagination": {"page": page, "page_size": page_size, "total": total, "total_pages": (total + page_size - 1) // page_size}},
    )


async def get_order(order_id: str, db: Session, customer: Customer):
    return success_response(
        status_code=status.HTTP_200_OK, message="Order retrieved successfully.",
        data=serialize_order(_own_order(db, order_id, customer)),
    )


def _not_payable(order: Order):
    messages = {"cancelled": "This order was cancelled. Add the pieces to your cart again."}
    error_response(
        status_code=status.HTTP_409_CONFLICT, message=messages.get(order.status, "This order is already paid."),
        data={"code": "ORDER_CANCELLED" if order.status == "cancelled" else "ALREADY_PAID"},
    )


async def pay_order(order_id: str, db: Session, cache: Cache, customer: Customer):
    """Pay now, for an order left unpaid. Asks Paystack about the last attempt first."""
    _require_paystack()
    email = customer.email
    await limit(cache, f"pay:{customer.id}", 30, 3600)
    order = _own_order(db, order_id, customer)
    if order.status != "processing":
        _not_payable(order)
    last = order.payments[-1]
    if last.status == "pending" and last.authorization_url:
        db.commit()
        try:
            result = await paystack.check(last.reference)
        except PaystackError:
            result = None  # Offer the same page again
        if result is not None:
            order, paid_now = settle(db, last.reference, result)
            await after_settle(cache, order, paid_now)

    order = _own_order(db, order_id, customer, lock=True)
    if order.status != "processing":
        db.rollback()
        _not_payable(order)
    payment = order.payments[-1]
    if payment.status != "pending":  # Paystack never accepts a used reference again
        payment = _new_payment(order)
        order.payments.append(payment)
    order.hold_expires_at = max(order.hold_expires_at, min(_hold(), order.created_at + LONGEST_HOLD))
    db.commit()
    if not payment.authorization_url and not await _start_payment(db, order, payment, email):
        return error_response(
            status_code=status.HTTP_502_BAD_GATEWAY, message="We could not reach Paystack. Try again in a moment.",
            data={"code": "PAYSTACK_UNAVAILABLE", "order_id": order_id},
        )
    return success_response(
        status_code=status.HTTP_200_OK, message="Continue to payment.",
        data={"order": serialize_order(order), "payment": _payment_link(payment)},
    )


def cancel_unpaid(db: Session, order_id: str, reason: str) -> Optional[Order]:
    """Cancels a processing order and puts its stock back. None if it is no longer processing."""
    order = load_order(db, order_id, lock=True)
    if order is None or order.status != "processing":
        db.commit()
        return None
    order.status, order.cancel_reason, order.cancelled_at = "cancelled", reason, _now()
    stock.put_back(db, order_lines(order))
    db.commit()
    return order


async def cancel_order(order_id: str, db: Session, cache: Cache, customer: Customer):
    """Customers may cancel only what they have not paid for."""
    _own_order(db, order_id, customer)
    order = cancel_unpaid(db, order_id, "customer")
    if order is None:
        return error_response(
            status_code=status.HTTP_409_CONFLICT, message="This order can no longer be cancelled here. Contact us for help.",
            data={"code": "CANNOT_CANCEL"},
        )
    await invalidate_catalogue(cache, *product_slugs(order))
    return success_response(status_code=status.HTTP_200_OK, message="Order cancelled.", data=serialize_order(order))
