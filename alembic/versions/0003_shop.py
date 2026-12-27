"""Accounts, checkout and community designs.

New tables: customers, customer_otps, body_profiles, saved_items, stock_items, cart_items,
orders, order_items, payments, shop_settings, designs, design_likes, design_reports.

Photo try-on moves from anonymous sessions to signed-in customers.

Revision ID: 0003_shop
Revises: 0002_catalogue
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0003_shop"
down_revision: Union[str, None] = "0002_catalogue"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('customers',
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('display_name', sa.String(length=40), nullable=True),
        sa.Column('email', sa.String(length=254), nullable=False),
        sa.Column('phone', sa.String(length=20), nullable=True),
        sa.Column('hashed_password', sa.String(), nullable=False),
        sa.Column('email_verified', sa.Boolean(), nullable=False),
        sa.Column('token_version', sa.Integer(), nullable=False),
        sa.Column('default_address', JSONB(), nullable=True),
        sa.Column('last_login', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_customers_email'), 'customers', ['email'], unique=True)
    op.create_index(op.f('ix_customers_id'), 'customers', ['id'], unique=False)
    op.create_table('shop_settings',
        sa.Column('id', sa.Integer(), autoincrement=False, nullable=False),
        sa.Column('delivery_fee', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('designs_need_approval', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('design_report_limit', sa.Integer(), server_default=sa.text('3'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('delivery_fee IS NULL OR delivery_fee >= 0', name='ck_shop_settings_fee'),
        sa.CheckConstraint('id = 1', name='ck_shop_settings_single'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_table('body_profiles',
        sa.Column('customer_id', sa.String(), nullable=False),
        sa.Column('preset', sa.String(length=8), nullable=False),
        sa.Column('volume', sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column('chest', sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column('waist', sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column('hip', sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column('shoulder', sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column('measured', JSONB(), nullable=False),
        sa.Column('unit', sa.String(length=2), nullable=False),
        sa.Column('skin_tone', sa.String(length=8), nullable=False),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("preset IN ('man', 'woman')", name='ck_body_profiles_preset'),
        sa.CheckConstraint("unit IN ('cm', 'in')", name='ck_body_profiles_unit'),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('customer_id')
    )
    op.create_index(op.f('ix_body_profiles_id'), 'body_profiles', ['id'], unique=False)
    op.create_table('customer_otps',
        sa.Column('customer_id', sa.String(), nullable=False),
        sa.Column('purpose', sa.String(length=20), nullable=False),
        sa.Column('code_digest', sa.String(length=64), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("purpose IN ('verify_email', 'reset_password')", name='ck_customer_otps_purpose'),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_customer_otps_id'), 'customer_otps', ['id'], unique=False)
    op.create_index('ix_customer_otps_lookup', 'customer_otps', ['customer_id', 'purpose'], unique=False)
    op.create_table('designs',
        sa.Column('customer_id', sa.String(), nullable=False),
        sa.Column('title', sa.String(length=80), nullable=False),
        sa.Column('description', sa.String(length=500), nullable=True),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('colour_id', sa.String(length=64), nullable=False),
        sa.Column('artwork', JSONB(none_as_null=True), nullable=True),
        sa.Column('front_url', sa.String(), nullable=True),
        sa.Column('front_public_id', sa.String(), nullable=True),
        sa.Column('back_url', sa.String(), nullable=True),
        sa.Column('back_public_id', sa.String(), nullable=True),
        sa.Column('preview_url', sa.String(), nullable=True),
        sa.Column('preview_public_id', sa.String(), nullable=True),
        sa.Column('preview_version', sa.String(), nullable=True),
        sa.Column('likes_count', sa.Integer(), nullable=False),
        sa.Column('try_ons_count', sa.Integer(), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('hidden_reason', sa.String(length=300), nullable=True),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('draft', 'pending', 'published', 'hidden')", name='ck_designs_status'),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_designs_customer_id'), 'designs', ['customer_id'], unique=False)
    op.create_index(op.f('ix_designs_id'), 'designs', ['id'], unique=False)
    op.create_index('ix_designs_status_published', 'designs', ['status', 'published_at'], unique=False)
    op.create_table('orders',
        sa.Column('order_number', sa.String(length=20), nullable=False),
        sa.Column('customer_id', sa.String(), nullable=False),
        sa.Column('idempotency_key', sa.String(length=64), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('subtotal', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('delivery_fee', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('total', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('delivery_address', JSONB(), nullable=False),
        sa.Column('customer_note', sa.String(length=500), nullable=True),
        sa.Column('hold_expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('shipped_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancel_reason', sa.String(length=20), nullable=True),
        sa.Column('refunded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('refund_amount', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('refund_note', sa.String(length=500), nullable=True),
        sa.Column('attention', sa.Text(), nullable=True),
        sa.Column('admin_note', sa.String(length=500), nullable=True),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('processing', 'paid', 'shipped', 'delivered', 'cancelled')", name='ck_orders_status'),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('customer_id', 'idempotency_key', name='uq_orders_customer_key')
    )
    op.create_index(op.f('ix_orders_customer_id'), 'orders', ['customer_id'], unique=False)
    op.create_index(op.f('ix_orders_id'), 'orders', ['id'], unique=False)
    op.create_index(op.f('ix_orders_order_number'), 'orders', ['order_number'], unique=True)
    op.create_index('ix_orders_status_created', 'orders', ['status', 'created_at'], unique=False)
    op.create_index('ix_orders_unpaid_hold', 'orders', ['hold_expires_at'], unique=False, postgresql_where=sa.text("status = 'processing'"))
    op.create_table('cart_items',
        sa.Column('customer_id', sa.String(), nullable=False),
        sa.Column('colourway_id', sa.String(), nullable=False),
        sa.Column('size_id', sa.String(length=64), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('quantity > 0', name='ck_cart_items_quantity'),
        sa.ForeignKeyConstraint(['colourway_id'], ['product_colourways.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('customer_id', 'colourway_id', 'size_id', name='uq_cart_items_line')
    )
    op.create_index(op.f('ix_cart_items_colourway_id'), 'cart_items', ['colourway_id'], unique=False)
    op.create_index(op.f('ix_cart_items_id'), 'cart_items', ['id'], unique=False)
    op.create_table('design_likes',
        sa.Column('design_id', sa.String(), nullable=False),
        sa.Column('customer_id', sa.String(), nullable=False),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['design_id'], ['designs.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('customer_id', 'design_id', name='uq_design_likes_person')
    )
    op.create_index(op.f('ix_design_likes_design_id'), 'design_likes', ['design_id'], unique=False)
    op.create_index(op.f('ix_design_likes_id'), 'design_likes', ['id'], unique=False)
    op.create_table('design_reports',
        sa.Column('design_id', sa.String(), nullable=False),
        sa.Column('customer_id', sa.String(), nullable=False),
        sa.Column('reason', sa.String(length=16), nullable=False),
        sa.Column('note', sa.String(length=300), nullable=True),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("reason IN ('offensive', 'copied', 'spam', 'other')", name='ck_design_reports_reason'),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['design_id'], ['designs.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('customer_id', 'design_id', name='uq_design_reports_person')
    )
    op.create_index(op.f('ix_design_reports_design_id'), 'design_reports', ['design_id'], unique=False)
    op.create_index(op.f('ix_design_reports_id'), 'design_reports', ['id'], unique=False)
    op.create_table('order_items',
        sa.Column('order_id', sa.String(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('colourway_id', sa.String(), nullable=False),
        sa.Column('product_id', sa.String(length=64), nullable=False),
        sa.Column('product_name', sa.String(length=120), nullable=False),
        sa.Column('colour_id', sa.String(length=64), nullable=False),
        sa.Column('colour_label', sa.String(length=64), nullable=False),
        sa.Column('size_id', sa.String(length=64), nullable=False),
        sa.Column('size_label', sa.String(length=32), nullable=False),
        sa.Column('picture_url', sa.String(), nullable=True),
        sa.Column('unit_price', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_order_items_id'), 'order_items', ['id'], unique=False)
    op.create_index(op.f('ix_order_items_order_id'), 'order_items', ['order_id'], unique=False)
    op.create_table('payments',
        sa.Column('order_id', sa.String(), nullable=False),
        sa.Column('reference', sa.String(length=64), nullable=False),
        sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('authorization_url', sa.String(), nullable=True),
        sa.Column('access_code', sa.String(length=64), nullable=True),
        sa.Column('paystack_id', sa.BigInteger(), nullable=True),
        sa.Column('channel', sa.String(length=32), nullable=True),
        sa.Column('gateway_response', sa.String(length=200), nullable=True),
        sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'success', 'failed')", name='ck_payments_status'),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_payments_id'), 'payments', ['id'], unique=False)
    op.create_index(op.f('ix_payments_order_id'), 'payments', ['order_id'], unique=False)
    op.create_index(op.f('ix_payments_reference'), 'payments', ['reference'], unique=True)
    op.create_table('saved_items',
        sa.Column('customer_id', sa.String(), nullable=False),
        sa.Column('colourway_id', sa.String(), nullable=False),
        sa.Column('size_id', sa.String(length=64), nullable=False),
        sa.Column('saved_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['colourway_id'], ['product_colourways.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('customer_id', 'colourway_id', name='uq_saved_items_piece')
    )
    op.create_index(op.f('ix_saved_items_colourway_id'), 'saved_items', ['colourway_id'], unique=False)
    op.create_index(op.f('ix_saved_items_customer_id'), 'saved_items', ['customer_id'], unique=False)
    op.create_index(op.f('ix_saved_items_id'), 'saved_items', ['id'], unique=False)
    op.create_table('stock_items',
        sa.Column('colourway_id', sa.String(), nullable=False),
        sa.Column('size_id', sa.String(length=64), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('quantity >= 0', name='ck_stock_items_quantity'),
        sa.ForeignKeyConstraint(['colourway_id'], ['product_colourways.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('colourway_id', 'size_id', name='uq_stock_items_variant')
    )
    op.create_index(op.f('ix_stock_items_id'), 'stock_items', ['id'], unique=False)
    # Photo try-on now belongs to customers. Earlier try-ons came from anonymous sessions, so they
    # keep their statistics but belong to nobody.
    op.add_column('try_ons', sa.Column('customer_id', sa.String(), nullable=True))
    op.add_column('try_ons', sa.Column('provider_person_id', sa.String(length=128), nullable=True))
    op.drop_index('ix_try_ons_session_id', table_name='try_ons')
    op.drop_constraint('uq_try_ons_session_key', 'try_ons', type_='unique')
    op.create_index(op.f('ix_try_ons_customer_id'), 'try_ons', ['customer_id'], unique=False)
    op.create_unique_constraint('uq_try_ons_customer_key', 'try_ons', ['customer_id', 'idempotency_key'])
    op.create_foreign_key('fk_try_ons_customer_id', 'try_ons', 'customers', ['customer_id'], ['id'], ondelete='SET NULL')
    op.drop_column('try_ons', 'session_id')


def downgrade() -> None:
    """Deletes every customer, order and design. Back up first."""
    op.add_column("try_ons", sa.Column("session_id", sa.String(64), nullable=True))
    # Every row needs its own value: (session_id, idempotency_key) must be unique again
    op.execute("UPDATE try_ons SET session_id = 'expired', idempotency_key = id")
    op.alter_column("try_ons", "session_id", nullable=False)
    op.drop_constraint("fk_try_ons_customer_id", "try_ons", type_="foreignkey")
    op.drop_constraint("uq_try_ons_customer_key", "try_ons", type_="unique")
    op.drop_index("ix_try_ons_customer_id", table_name="try_ons")
    op.create_unique_constraint("uq_try_ons_session_key", "try_ons", ["session_id", "idempotency_key"])
    op.create_index("ix_try_ons_session_id", "try_ons", ["session_id"])
    op.drop_column("try_ons", "provider_person_id")
    op.drop_column("try_ons", "customer_id")
    for table in (
        "stock_items", "saved_items", "payments", "order_items", "design_reports",
        "design_likes", "cart_items", "orders", "designs", "customer_otps",
        "body_profiles", "shop_settings", "customers",
    ):
        op.drop_table(table)
