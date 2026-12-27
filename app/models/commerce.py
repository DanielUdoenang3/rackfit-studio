"""Stock, carts, orders, payments and the shop settings an admin controls."""
from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
    UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from app.models.base_models import BaseModel
from app.utils.database import Base

# processing: placed, not paid yet. The rest follow payment.
ORDER_STATUSES = ("processing", "paid", "shipped", "delivered", "cancelled")
PAYMENT_STATUSES = ("pending", "success", "failed")


class StockItem(BaseModel):
    """How many are left of one colour in one size. No row means none."""

    __tablename__ = "stock_items"

    colourway_id = Column(String, ForeignKey("product_colourways.id", ondelete="CASCADE"), nullable=False)
    size_id = Column(String(64), nullable=False)
    quantity = Column(Integer, nullable=False, default=0)

    colourway = relationship("ProductColourway", back_populates="stock_items")

    __table_args__ = (
        UniqueConstraint("colourway_id", "size_id", name="uq_stock_items_variant"),
        CheckConstraint("quantity >= 0", name="ck_stock_items_quantity"),
    )


class CartItem(BaseModel):
    """One line of a customer's cart. Holds no price: prices are always read from the product."""

    __tablename__ = "cart_items"

    customer_id = Column(String, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False)
    colourway_id = Column(String, ForeignKey("product_colourways.id", ondelete="CASCADE"), nullable=False, index=True)
    size_id = Column(String(64), nullable=False)
    quantity = Column(Integer, nullable=False)

    colourway = relationship("ProductColourway")

    __table_args__ = (
        UniqueConstraint("customer_id", "colourway_id", "size_id", name="uq_cart_items_line"),
        CheckConstraint("quantity > 0", name="ck_cart_items_quantity"),
    )


class Order(BaseModel):
    __tablename__ = "orders"

    order_number = Column(String(20), unique=True, index=True, nullable=False)
    # Orders are financial records, so a customer with orders cannot simply be deleted.
    customer_id = Column(String, ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True)
    idempotency_key = Column(String(64), nullable=True)
    status = Column(String(12), nullable=False, default="processing")

    currency = Column(String(3), nullable=False, default="NGN")
    subtotal = Column(Numeric(12, 2), nullable=False)
    delivery_fee = Column(Numeric(12, 2), nullable=False)
    total = Column(Numeric(12, 2), nullable=False)
    delivery_address = Column(JSONB, nullable=False)  # As it was when the order was placed
    customer_note = Column(String(500), nullable=True)

    # Unpaid orders hold their stock until this time, then are cancelled and the stock returns.
    hold_expires_at = Column(DateTime(timezone=True), nullable=False)

    paid_at = Column(DateTime(timezone=True), nullable=True)
    shipped_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancel_reason = Column(String(20), nullable=True)  # unpaid | customer | admin

    # Refunds are made by hand in the Paystack dashboard and only recorded here.
    refunded_at = Column(DateTime(timezone=True), nullable=True)
    refund_amount = Column(Numeric(12, 2), nullable=True)
    refund_note = Column(String(500), nullable=True)

    # Something a person must look at (paid twice, paid too late, wrong amount). Null when fine.
    attention = Column(Text, nullable=True)
    admin_note = Column(String(500), nullable=True)

    customer = relationship("Customer")
    items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan", order_by="OrderItem.position")
    payments = relationship("Payment", back_populates="order", cascade="all, delete-orphan", order_by="Payment.created_at, Payment.id")

    __table_args__ = (
        UniqueConstraint("customer_id", "idempotency_key", name="uq_orders_customer_key"),
        CheckConstraint("status IN ('processing', 'paid', 'shipped', 'delivered', 'cancelled')", name="ck_orders_status"),
        Index("ix_orders_status_created", "status", "created_at"),
        Index("ix_orders_unpaid_hold", "hold_expires_at", postgresql_where=text("status = 'processing'")),
    )


class OrderItem(BaseModel):
    """A copy of what was bought, so later price or name changes never alter an order."""

    __tablename__ = "order_items"

    order_id = Column(String, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    position = Column(Integer, nullable=False, default=0)
    colourway_id = Column(String, nullable=False)  # No foreign key: the product may be deleted later
    product_id = Column(String(64), nullable=False)
    product_name = Column(String(120), nullable=False)
    colour_id = Column(String(64), nullable=False)
    colour_label = Column(String(64), nullable=False)
    size_id = Column(String(64), nullable=False)
    size_label = Column(String(32), nullable=False)
    picture_url = Column(String, nullable=True)
    unit_price = Column(Numeric(12, 2), nullable=False)
    quantity = Column(Integer, nullable=False)

    order = relationship("Order", back_populates="items")


class Payment(BaseModel):
    """One attempt to pay an order through Paystack."""

    __tablename__ = "payments"

    order_id = Column(String, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    reference = Column(String(64), unique=True, index=True, nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(3), nullable=False, default="NGN")
    status = Column(String(10), nullable=False, default="pending")
    authorization_url = Column(String, nullable=True)
    access_code = Column(String(64), nullable=True)
    paystack_id = Column(BigInteger, nullable=True)
    channel = Column(String(32), nullable=True)            # card, bank_transfer, ussd...
    gateway_response = Column(String(200), nullable=True)
    paid_at = Column(DateTime(timezone=True), nullable=True)

    order = relationship("Order", back_populates="payments")

    __table_args__ = (CheckConstraint("status IN ('pending', 'success', 'failed')", name="ck_payments_status"),)


class ShopSettings(Base):
    """One row (id = 1) of settings an admin can change without a deploy."""

    __tablename__ = "shop_settings"

    id = Column(Integer, primary_key=True, autoincrement=False)
    # Null until an admin sets it. Checkout refuses to guess.
    delivery_fee = Column(Numeric(12, 2), nullable=True)
    # Off: published designs go live at once. On: an admin approves them first.
    designs_need_approval = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    # A design is hidden for review once this many different people have reported it.
    design_report_limit = Column(Integer, nullable=False, default=3, server_default=text("3"))
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_shop_settings_single"),
        CheckConstraint("delivery_fee IS NULL OR delivery_fee >= 0", name="ck_shop_settings_fee"),
    )
