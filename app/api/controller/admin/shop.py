from typing import Optional

from fastapi import Depends, Query
from sqlalchemy.orm import Session

from app.models.admin import Admin
from app.schema.commerce import AdjustStock, RecordRefund, SetStock, UpdateOrder, UpdateShopSettings
from app.schema.design import ReviewDesign
from app.services import designs, get_current_admin, shop_settings, stock
from app.services.admin import orders
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db

PAGE = Query(1, ge=1)
PAGE_SIZE = Query(20, ge=1, le=100)


# ─── Settings ───────────────────────────────────────────────────────────────────

async def get_settings_controller(db: Session = Depends(get_db), _: Admin = Depends(get_current_admin)):
    return await shop_settings.get_shop_settings(db=db)


async def update_settings_controller(data: UpdateShopSettings, db: Session = Depends(get_db), _: Admin = Depends(get_current_admin)):
    return await shop_settings.update_shop_settings(data=data, db=db)


# ─── Stock ──────────────────────────────────────────────────────────────────────

async def low_stock_controller(
    at_most: int = Query(5, ge=0, le=1000), db: Session = Depends(get_db), _: Admin = Depends(get_current_admin)
):
    return await stock.low_stock(db=db, at_most=at_most)


async def get_stock_controller(product_id: str, db: Session = Depends(get_db), _: Admin = Depends(get_current_admin)):
    return await stock.get_stock(product_id, db=db)


async def set_stock_controller(
    product_id: str, data: SetStock, db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)
):
    return await stock.set_stock(product_id, data=data, db=db, cache=cache)


async def adjust_stock_controller(
    product_id: str, data: AdjustStock, db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)
):
    return await stock.adjust_stock(product_id, data=data, db=db, cache=cache)


# ─── Orders and customers ───────────────────────────────────────────────────────

async def list_orders_controller(
    page: int = PAGE, page_size: int = PAGE_SIZE,
    status: Optional[str] = Query(None, description="processing, paid, shipped, delivered or cancelled"),
    search: Optional[str] = Query(None, description="Order number, customer name or email"),
    needs_attention: Optional[bool] = Query(None),
    db: Session = Depends(get_db), _: Admin = Depends(get_current_admin),
):
    return await orders.list_all_orders(
        db=db, page=page, page_size=page_size, status_filter=status, search=search, needs_attention=needs_attention
    )


async def get_order_controller(order_id: str, db: Session = Depends(get_db), _: Admin = Depends(get_current_admin)):
    return await orders.get_any_order(order_id, db=db)


async def update_order_controller(
    order_id: str, data: UpdateOrder, db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)
):
    return await orders.update_order(order_id, data=data, db=db, cache=cache)


async def record_refund_controller(order_id: str, data: RecordRefund, db: Session = Depends(get_db), _: Admin = Depends(get_current_admin)):
    return await orders.record_refund(order_id, data=data, db=db)


async def list_customers_controller(
    page: int = PAGE, page_size: int = PAGE_SIZE, search: Optional[str] = Query(None, description="Name, email or phone"),
    db: Session = Depends(get_db), _: Admin = Depends(get_current_admin),
):
    return await orders.list_customers(db=db, page=page, page_size=page_size, search=search)


# ─── Designs ────────────────────────────────────────────────────────────────────

async def list_designs_controller(
    page: int = PAGE, page_size: int = PAGE_SIZE, status: Optional[str] = Query(None, description="pending, published or hidden"),
    reported: Optional[bool] = Query(None, description="true: only designs with open reports"),
    db: Session = Depends(get_db), _: Admin = Depends(get_current_admin),
):
    return await designs.admin_list_designs(db=db, page=page, page_size=page_size, status_filter=status, reported=reported)


async def review_design_controller(
    design_id: str, data: ReviewDesign, db: Session = Depends(get_db), cache: Cache = Depends(get_cache), _: Admin = Depends(get_current_admin)
):
    return await designs.review_design(design_id, data=data, db=db, cache=cache)
