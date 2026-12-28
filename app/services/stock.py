"""
Stock: how many are left of each colour in each size.

Taking stock is one conditional UPDATE (quantity >= n), so two shoppers can never both buy the
last one, whatever the timing and however many servers are running.
"""
from typing import Dict, Iterable, List, Optional, Tuple

from fastapi import status
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.models.commerce import StockItem
from app.models.product import Product, ProductColourway
from app.schema.commerce import AdjustStock, SetStock
from app.services.product import invalidate_catalogue, stock_map
from app.utils.cache import Cache
from app.utils.custom_response import error_response, success_response

Line = Tuple[str, str, int]  # colourway id, size id, quantity


def read_stock(db: Session, colourway_ids: Iterable[str]) -> Dict[Tuple[str, str], int]:
    rows = db.execute(
        select(StockItem.colourway_id, StockItem.size_id, StockItem.quantity)
        .where(StockItem.colourway_id.in_(list(colourway_ids)))
    ).all()
    return {(r.colourway_id, r.size_id): r.quantity for r in rows}


def take(db: Session, lines: List[Line]) -> Optional[Tuple[str, str]]:
    """
    Takes every line or, on the first that is short, returns it. The caller must then roll back.
    Lines are taken in a fixed order so that two orders can never wait for each other for ever.
    """
    for colourway_id, size_id, quantity in sorted(lines):
        taken = db.execute(
            update(StockItem)
            .where(StockItem.colourway_id == colourway_id, StockItem.size_id == size_id, StockItem.quantity >= quantity)
            .values(quantity=StockItem.quantity - quantity).returning(StockItem.id)
        ).first()
        if taken is None:
            return colourway_id, size_id
    return None


def put_back(db: Session, lines: List[Line]) -> None:
    """A colour deleted since the order simply has no row, and is skipped."""
    for colourway_id, size_id, quantity in sorted(lines):
        db.execute(
            update(StockItem).where(StockItem.colourway_id == colourway_id, StockItem.size_id == size_id)
            .values(quantity=StockItem.quantity + quantity)
        )


# ─── Admin ──────────────────────────────────────────────────────────────────────

def _product(db: Session, product_id: str) -> Product:
    product = db.execute(
        select(Product).options(selectinload(Product.colourways).selectinload(ProductColourway.stock_items))
        .where((Product.slug == product_id) | (Product.id == product_id)).execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if product is None:
        error_response(status_code=status.HTTP_404_NOT_FOUND, message="Product not found.")
    return product


def _payload(product: Product, message: str):
    stock = stock_map(product)
    return success_response(status_code=status.HTTP_200_OK, message=message, data={
        "product_id": product.slug, "name": product.name, "stock": stock,
        "total": sum(q for sizes in stock.values() for q in sizes.values()),
    })


def _colour(product: Product, colour_id: str, size_id: str) -> ProductColourway:
    colourway = next((c for c in product.colourways if c.slug == colour_id), None)
    if colourway is None or not any(s["id"] == size_id for s in product.sizes or []):
        error_response(status_code=status.HTTP_400_BAD_REQUEST, message=f"{product.name} has no {colour_id} in size {size_id}.")
    return colourway


async def get_stock(product_id: str, db: Session):
    return _payload(_product(db, product_id), "Stock retrieved successfully.")


async def set_stock(product_id: str, data: SetStock, db: Session, cache: Cache):
    product = _product(db, product_id)
    for item in data.items:
        colourway = _colour(product, item.colour_id, item.size_id)
        db.execute(
            insert(StockItem).values(colourway_id=colourway.id, size_id=item.size_id, quantity=item.quantity)
            .on_conflict_do_update(constraint="uq_stock_items_variant", set_={"quantity": item.quantity, "updated_at": func.now()})
        )
    db.commit()
    await invalidate_catalogue(cache, product.slug)
    return _payload(_product(db, product_id), "Stock updated successfully.")


async def adjust_stock(product_id: str, data: AdjustStock, db: Session, cache: Cache):
    """Adds or removes, so a delivery can be booked in while people are buying."""
    product = _product(db, product_id)
    colourway = _colour(product, data.colour_id, data.size_id)
    db.execute(
        insert(StockItem).values(colourway_id=colourway.id, size_id=data.size_id, quantity=0)
        .on_conflict_do_nothing(constraint="uq_stock_items_variant")
    )
    changed = db.execute(
        update(StockItem)
        .where(StockItem.colourway_id == colourway.id, StockItem.size_id == data.size_id, StockItem.quantity + data.change >= 0)
        .values(quantity=StockItem.quantity + data.change).returning(StockItem.id)
    ).first()
    if changed is None:
        db.rollback()
        return error_response(status_code=status.HTTP_400_BAD_REQUEST, message="There are not that many left to remove.")
    db.commit()
    await invalidate_catalogue(cache, product.slug)
    return _payload(_product(db, product_id), "Stock updated successfully.")


async def low_stock(db: Session, at_most: int = 5):
    """Every colour and size with this many or fewer left, including those never stocked."""
    products = db.execute(
        select(Product).options(selectinload(Product.colourways).selectinload(ProductColourway.stock_items))
        .where(Product.is_active.is_(True)).order_by(Product.sort_order, Product.name)
    ).scalars().all()
    items = []
    for p in products:
        colours, sizes = {c.slug: c.label for c in p.colourways}, {s["id"]: s["label"] for s in p.sizes or []}
        items += [
            {"product_id": p.slug, "product_name": p.name, "colour_id": colour, "colour_label": colours[colour],
             "size_id": size, "size_label": sizes[size], "quantity": quantity}
            for colour, left in stock_map(p).items() for size, quantity in left.items() if quantity <= at_most
        ]
    items.sort(key=lambda i: i["quantity"])
    return success_response(
        status_code=status.HTTP_200_OK, message="Low stock retrieved successfully.", data={"items": items, "total": len(items)}
    )
