"""
The cart, kept on the server for each customer.

It stores only what was chosen and how many. Prices, names and stock are read from the product
every time, so the cart can never show, or charge, an old price.
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import List, Optional

from fastapi import status
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from app.models.commerce import CartItem
from app.models.customer import Customer
from app.models.product import ProductColourway
from app.schema.commerce import MAX_PER_LINE, CartAdd, CartQuantity
from app.services.customer.profile import find_piece, piece_not_found
from app.services.shop_settings import read_settings
from app.services.stock import read_stock
from app.utils.custom_response import error_response, success_response

MAX_LINES = 100  # The website's own basket holds 60, and moves in on top of what is here
CURRENCY = "NGN"


@dataclass(frozen=True)
class CartLine:
    """A cart line joined with what the product says right now."""
    id: str
    colourway: ProductColourway
    size_id: str
    size_label: str
    quantity: int
    left: int
    unit_price: Decimal
    problem: Optional[str]  # Why it cannot be bought, or None

    @property
    def total(self) -> Decimal:
        return self.unit_price * self.quantity


def _problem(colourway: ProductColourway, size: Optional[dict], quantity: int, left: int) -> Optional[str]:
    product = colourway.product
    if not product.is_active or not colourway.available or size is None or not size.get("available", True):
        return "UNAVAILABLE"
    if product.currency != CURRENCY or product.price_amount <= 0 or product.price_placeholder:
        return "NOT_PRICED"  # Never charge 148 dollars as 148 naira, or sell at a sample price
    if left <= 0:
        return "SOLD_OUT"
    return "NOT_ENOUGH" if left < quantity else None


PROBLEMS = {
    "UNAVAILABLE": "This piece is no longer available.",
    "NOT_PRICED": "This piece is not for sale yet.",
    "SOLD_OUT": "Sold out in this size.",
    "NOT_ENOUGH": "Only {left} left in this size.",
}


def problem_message(problem: str, left: int) -> str:
    return PROBLEMS[problem].format(left=left)


def read_cart(db: Session, customer_id: str) -> List[CartLine]:
    items = db.execute(
        select(CartItem).options(joinedload(CartItem.colourway).joinedload(ProductColourway.product))
        .where(CartItem.customer_id == customer_id).order_by(CartItem.created_at, CartItem.id)
        .execution_options(populate_existing=True)
    ).scalars().all()
    stock = read_stock(db, {i.colourway_id for i in items})
    lines = []
    for item in items:
        size = next((s for s in item.colourway.product.sizes or [] if s["id"] == item.size_id), None)
        left = stock.get((item.colourway_id, item.size_id), 0)
        lines.append(CartLine(
            id=item.id, colourway=item.colourway, size_id=item.size_id, size_label=size["label"] if size else item.size_id,
            quantity=item.quantity, left=left, unit_price=item.colourway.product.price_amount,
            problem=_problem(item.colourway, size, item.quantity, left),
        ))
    return lines


def serialize_line(line: CartLine) -> dict:
    product = line.colourway.product
    return {
        "id": line.id,
        "product_id": product.slug, "product_name": product.name,
        "colour_id": line.colourway.slug, "colour_label": line.colourway.label,
        "size_id": line.size_id, "size_label": line.size_label,
        "picture_url": line.colourway.picture_url or line.colourway.garment_image_url,
        "unit_price": float(line.unit_price), "quantity": line.quantity, "line_total": float(line.total),
        "in_stock": line.left,
        "problem": {"code": line.problem, "message": problem_message(line.problem, line.left)} if line.problem else None,
    }


def _cart(db: Session, customer: Customer) -> dict:
    """Lines with a problem are shown but not added up."""
    lines = read_cart(db, customer.id)
    fee = read_settings(db).delivery_fee
    good = [line for line in lines if not line.problem]
    subtotal = sum((line.total for line in good), Decimal(0))
    return {
        "items": [serialize_line(line) for line in lines],
        "count": sum(line.quantity for line in lines),
        "currency": CURRENCY,
        "subtotal": float(subtotal),
        "delivery_fee": float(fee) if fee is not None else None,
        "total": float(subtotal + fee) if fee is not None and good else None,
        "can_check_out": bool(lines) and len(good) == len(lines) and fee is not None,
    }


def _reply(db: Session, customer: Customer, message: str):
    return success_response(status_code=status.HTTP_200_OK, message=message, data=_cart(db, customer))


def _refuse(code: str, message: str):
    """Always 409: the website reads that as "no" and goes on, and anything else as a fault."""
    error_response(status_code=status.HTTP_409_CONFLICT, message=message, data={"code": code})


def _short(line_left: int):
    problem = "NOT_ENOUGH" if line_left > 0 else "SOLD_OUT"
    error_response(
        status_code=status.HTTP_409_CONFLICT, message=problem_message(problem, line_left),
        data={"code": problem, "in_stock": line_left},
    )


async def get_cart(db: Session, customer: Customer):
    return _reply(db, customer, "Cart retrieved successfully.")


async def add_to_cart(data: CartAdd, db: Session, customer: Customer):
    colourway = find_piece(db, data)
    if colourway is None:
        piece_not_found()
    size = next(s for s in colourway.product.sizes if s["id"] == data.size_id)
    left = read_stock(db, [colourway.id]).get((colourway.id, data.size_id), 0)
    problem = _problem(colourway, size, 1, left)
    if problem:
        return error_response(
            status_code=status.HTTP_409_CONFLICT, message=problem_message(problem, left), data={"code": problem, "in_stock": left}
        )
    others = db.execute(
        select(func.count()).select_from(CartItem)
        .where(CartItem.customer_id == customer.id, ~((CartItem.colourway_id == colourway.id) & (CartItem.size_id == data.size_id)))
    ).scalar_one()
    if others >= MAX_LINES:
        return _refuse("CART_FULL", f"A cart holds up to {MAX_LINES} different pieces.")

    quantity = db.execute(
        insert(CartItem).values(customer_id=customer.id, colourway_id=colourway.id, size_id=data.size_id, quantity=data.quantity)
        .on_conflict_do_update(constraint="uq_cart_items_line", set_={"quantity": CartItem.quantity + data.quantity})
        .returning(CartItem.quantity)
    ).scalar_one()
    if quantity > left:
        db.rollback()
        _short(left)
    if quantity > MAX_PER_LINE:
        db.rollback()
        return _refuse("TOO_MANY", f"You can buy up to {MAX_PER_LINE} of one piece.")
    db.commit()
    return _reply(db, customer, "Added to your cart.")


def _line_not_found():
    error_response(status_code=status.HTTP_404_NOT_FOUND, message="That piece is not in your cart.")


async def set_quantity(item_id: str, data: CartQuantity, db: Session, customer: Customer):
    item = db.execute(select(CartItem).where(CartItem.id == item_id, CartItem.customer_id == customer.id)).scalar_one_or_none()
    if item is None:
        _line_not_found()
    left = read_stock(db, [item.colourway_id]).get((item.colourway_id, item.size_id), 0)
    if data.quantity > left:
        _short(left)
    db.execute(update(CartItem).where(CartItem.id == item.id).values(quantity=data.quantity))
    db.commit()
    return _reply(db, customer, "Cart updated.")


async def remove_from_cart(item_id: str, db: Session, customer: Customer):
    gone = db.execute(
        delete(CartItem).where(CartItem.id == item_id, CartItem.customer_id == customer.id).returning(CartItem.id)
    ).first()
    if gone is None:
        _line_not_found()
    db.commit()
    return _reply(db, customer, "Removed from your cart.")


async def clear_cart(db: Session, customer: Customer):
    db.execute(delete(CartItem).where(CartItem.customer_id == customer.id))
    db.commit()
    return _reply(db, customer, "Cart emptied.")
