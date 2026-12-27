import json

from fastapi import Depends, Query, Request
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.schema.commerce import CartAdd, CartQuantity, CreateOrder, VerifyPayment
from app.services import get_current_customer, orders
from app.services.customer import cart
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db


async def get_cart_controller(customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await cart.get_cart(db=db, customer=customer)


async def add_to_cart_controller(
    data: CartAdd, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)
):
    return await cart.add_to_cart(data=data, db=db, customer=customer)


async def set_quantity_controller(
    item_id: str, data: CartQuantity, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)
):
    return await cart.set_quantity(item_id=item_id, data=data, db=db, customer=customer)


async def remove_from_cart_controller(
    item_id: str, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)
):
    return await cart.remove_from_cart(item_id=item_id, db=db, customer=customer)


async def clear_cart_controller(customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await cart.clear_cart(db=db, customer=customer)


async def create_order_controller(
    data: CreateOrder, customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await orders.create_order(data=data, db=db, cache=cache, customer=customer)


async def list_orders_controller(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db),
):
    return await orders.list_orders(db=db, customer=customer, page=page, page_size=page_size)


async def get_order_controller(order_id: str, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await orders.get_order(order_id=order_id, db=db, customer=customer)


async def pay_order_controller(
    order_id: str, customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await orders.pay_order(order_id=order_id, db=db, cache=cache, customer=customer)


async def cancel_order_controller(
    order_id: str, customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await orders.cancel_order(order_id=order_id, db=db, cache=cache, customer=customer)


async def verify_payment_controller(
    data: VerifyPayment, customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await orders.verify_payment(reference=data.reference, db=db, cache=cache, customer=customer)


async def paystack_webhook_controller(request: Request, db: Session = Depends(get_db), cache: Cache = Depends(get_cache)):
    """The signature covers the exact bytes Paystack sent, so the body is read raw."""
    body = await request.body()
    try:
        event = json.loads(body)
    except ValueError:
        event = None
    return await orders.handle_webhook(
        body=body, signature=request.headers.get("x-paystack-signature"),
        event=event if isinstance(event, dict) else {}, db=db, cache=cache,
    )
