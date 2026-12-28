"""
The product catalogue.

Mirrors the frontend's catalogue contract (src/domain/catalog/schema.ts) field for field, so the
API can hand the shop exactly what productSchema.parse() expects. One product feeds three engines
that know nothing about each other: photo try-on, the avatar renderer and the fit engine.

Nested, product-level structures (sizes, ease bands, asset, rights) are JSONB: they are always read
and written together with their product and validated by app/schema/product.py before saving.
Colourways are rows of their own because each one owns uploaded pictures and is looked up by
photo try-on.
"""
from sqlalchemy import (
    Boolean, CheckConstraint, Column, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from app.models.base_models import BaseModel
from app.models.brand import Brand

CATEGORIES = ("tops", "bottoms", "shoes", "accessories")
# What a product can honestly do. UI actions key off this, never off category.
MODES = ("rack", "avatar", "photo", "fit")
STRETCH = ("none", "low", "high")


class Product(BaseModel):
    __tablename__ = "products"

    # The public id. Joined with a colourway id it makes the variant id: "halo-bomber.lilac".
    slug = Column(String(64), unique=True, index=True, nullable=False)
    name = Column(String(120), nullable=False)
    category = Column(String(16), nullable=False, index=True)
    summary = Column(Text, nullable=False)
    material = Column(String(200), nullable=False)
    # Null when the seller has not said. The UI must not guess.
    stretch = Column(String(8), nullable=True)

    # Finer sizing. Null means nobody has said, and the shop then says so instead of guessing.
    tolerance = Column(JSONB(none_as_null=True), nullable=True)        # {point: cm more or less}
    stretch_percent = Column(JSONB(none_as_null=True), nullable=True)  # {across, along}
    toe_shape = Column(String(8), nullable=True)                       # Shoes only
    brand_id = Column(String(64), ForeignKey("brands.id"), nullable=True, index=True)

    price_amount = Column(Numeric(12, 2), nullable=False, default=0)
    currency = Column(String(3), nullable=False, default="NGN")
    # A placeholder is a sample price. The shop says so beside it.
    price_placeholder = Column(Boolean, nullable=False, default=False)

    hero = Column(Boolean, nullable=False, default=False)
    fresh = Column(Boolean, nullable=False, default=False)  # Shown as new in the shop
    modes = Column(JSONB, nullable=False, default=list)

    sizes = Column(JSONB, nullable=False, default=list)           # [SizeSpec]
    default_size_id = Column(String(64), nullable=False)
    compare_size_ids = Column(JSONB, nullable=True)               # [a, b] or null
    ease_bands = Column(JSONB, nullable=False, default=dict)      # {fitPoint: {min, max, critical}}
    asset = Column(JSONB, nullable=False)                         # {kind, finish, version, coversFootCm, fittedSizeIds}
    rights = Column(JSONB, nullable=False)                        # {owner, license}

    # Backend only: hidden products are not served to the shop.
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    sort_order = Column(Integer, nullable=False, default=0)

    brand = relationship(Brand)
    colourways = relationship(
        "ProductColourway",
        back_populates="product",
        cascade="all, delete-orphan",
        order_by="(ProductColourway.sort_order, ProductColourway.created_at, ProductColourway.id)",
    )

    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="ck_products_slug_format"),
        CheckConstraint("category IN ('tops', 'bottoms', 'shoes', 'accessories')", name="ck_products_category"),
        CheckConstraint("stretch IS NULL OR stretch IN ('none', 'low', 'high')", name="ck_products_stretch"),
        CheckConstraint("price_amount >= 0", name="ck_products_price"),
        CheckConstraint("toe_shape IS NULL OR toe_shape IN ('round', 'almond', 'square', 'pointed')", name="ck_products_toe_shape"),
    )


class ProductColourway(BaseModel):
    __tablename__ = "product_colourways"

    product_id = Column(String, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    slug = Column(String(64), nullable=False)
    label = Column(String(64), nullable=False)
    hex = Column(String(7), nullable=False)
    trim_hex = Column(String(7), nullable=False)  # Rib, lining and trim colour
    available = Column(Boolean, nullable=False, default=True)
    sort_order = Column(Integer, nullable=False, default=0)

    # The garment picture sent to Clothsy. Its presence is what the shop sees as `photo`.
    garment_image_url = Column(String, nullable=True)
    garment_image_public_id = Column(String, nullable=True)
    garment_image_version = Column(String, nullable=True)

    # A display picture, for a colour added by the seller (ours have rendered stills).
    picture_url = Column(String, nullable=True)
    picture_public_id = Column(String, nullable=True)

    product = relationship("Product", back_populates="colourways")
    stock_items = relationship("StockItem", back_populates="colourway", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("product_id", "slug", name="uq_colourway_product_slug"),
        CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="ck_colourways_slug_format"),
        CheckConstraint("hex ~ '^#[0-9a-f]{6}$' AND trim_hex ~ '^#[0-9a-f]{6}$'", name="ck_colourways_hex"),
    )

    @property
    def variant_id(self) -> str:
        return f"{self.product.slug}.{self.slug}"
