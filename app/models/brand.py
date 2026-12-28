"""
Brands and their size charts.

A chart says which body a brand makes a size for. That is not the product's own `garment`, which
says how large the finished piece is. One brand's size is never turned into another's.
"""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from app.utils.database import Base

CUTS = ("woman", "man", "unisex")


class Brand(Base):
    __tablename__ = "brands"

    id = Column(String(64), primary_key=True)  # Chosen by the admin: "rackfit"
    name = Column(String(120), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    sizes = relationship("BrandSize", cascade="all, delete-orphan", passive_deletes=True, order_by="BrandSize.position")

    __table_args__ = (CheckConstraint("id ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="ck_brands_id_format"),)


class BrandSize(Base):
    """One size of one chart. A brand has a chart for each category and cut."""

    __tablename__ = "brand_sizes"

    brand_id = Column(String(64), ForeignKey("brands.id", ondelete="CASCADE"), primary_key=True)
    category = Column(String(16), primary_key=True)
    cut = Column(String(8), primary_key=True)
    label = Column(String(32), primary_key=True)          # "M", or "42"
    position = Column(Integer, nullable=False)            # Small to large, as sent
    body = Column(JSONB, nullable=False, default=dict)    # {point: {min, max}} in cm
    foot_length_mm = Column(Numeric(4, 1), nullable=True)
    foot_width_mm = Column(Numeric(4, 1), nullable=True)

    __table_args__ = (
        CheckConstraint("category IN ('tops', 'bottoms', 'shoes', 'accessories')", name="ck_brand_sizes_category"),
        CheckConstraint("cut IN ('woman', 'man', 'unisex')", name="ck_brand_sizes_cut"),
    )
