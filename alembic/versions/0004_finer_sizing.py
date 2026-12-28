"""Finer sizing: brands with size charts, new product fields, and four more body measurements.

Only adds, and every new column may be empty, so the code that is running keeps working while
this runs. Safe to run before the new code is deployed.

Revision ID: 0004_finer_sizing
Revises: 0003_shop
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0004_finer_sizing"
down_revision: Union[str, None] = "0003_shop"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BODY_POINTS = ("height", "inseam", "foot_length", "foot_width")


def upgrade() -> None:
    op.create_table('brands',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("id ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name='ck_brands_id_format'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_table('brand_sizes',
        sa.Column('brand_id', sa.String(length=64), nullable=False),
        sa.Column('category', sa.String(length=16), nullable=False),
        sa.Column('cut', sa.String(length=8), nullable=False),
        sa.Column('label', sa.String(length=32), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('body', JSONB(), nullable=False),
        sa.Column('foot_length_mm', sa.Numeric(precision=4, scale=1), nullable=True),
        sa.Column('foot_width_mm', sa.Numeric(precision=4, scale=1), nullable=True),
        sa.CheckConstraint("category IN ('tops', 'bottoms', 'shoes', 'accessories')", name='ck_brand_sizes_category'),
        sa.CheckConstraint("cut IN ('woman', 'man', 'unisex')", name='ck_brand_sizes_cut'),
        sa.ForeignKeyConstraint(['brand_id'], ['brands.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('brand_id', 'category', 'cut', 'label')
    )
    op.add_column('products', sa.Column('tolerance', JSONB(none_as_null=True), nullable=True))
    op.add_column('products', sa.Column('stretch_percent', JSONB(none_as_null=True), nullable=True))
    op.add_column('products', sa.Column('toe_shape', sa.String(length=8), nullable=True))
    op.add_column('products', sa.Column('brand_id', sa.String(length=64), nullable=True))
    op.create_index(op.f('ix_products_brand_id'), 'products', ['brand_id'], unique=False)
    op.create_foreign_key('products_brand_id_fkey', 'products', 'brands', ['brand_id'], ['id'])
    op.create_check_constraint(
        'ck_products_toe_shape', 'products', "toe_shape IS NULL OR toe_shape IN ('round', 'almond', 'square', 'pointed')"
    )
    for point in BODY_POINTS:
        op.add_column('body_profiles', sa.Column(point, sa.Numeric(precision=5, scale=1), nullable=True))


def downgrade() -> None:
    for point in reversed(BODY_POINTS):
        op.drop_column('body_profiles', point)
    op.drop_constraint('ck_products_toe_shape', 'products', type_='check')
    op.drop_constraint('products_brand_id_fkey', 'products', type_='foreignkey')
    op.drop_index(op.f('ix_products_brand_id'), table_name='products')
    for column in ('brand_id', 'toe_shape', 'stretch_percent', 'tolerance'):
        op.drop_column('products', column)
    op.drop_table('brand_sizes')
    op.drop_table('brands')
