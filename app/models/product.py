from sqlalchemy import (
    Boolean, CheckConstraint, Column, ForeignKey, Integer, JSON, Numeric, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.models.base_models import BaseModel

# Where a product can be shown. Photo try-on is only offered for products with "photo",
# because Clothsy documents garments only (shoes and the beanie are not).
PRODUCT_MODES = ("rack", "avatar", "photo")


class Product(BaseModel):
    __tablename__ = "products"

    # The slug is the public id. Joined with a colourway slug it makes the variant id:
    # halo-bomber + lilac -> "halo-bomber.lilac"
    slug = Column(String(64), unique=True, index=True, nullable=False)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String(64), nullable=True, index=True)
    price = Column(Numeric(12, 2), nullable=True)
    currency = Column(String(3), nullable=False, default="NGN")
    sizes = Column(JSON, nullable=False, default=list)
    modes = Column(JSON, nullable=False, default=lambda: ["rack", "avatar", "photo"])
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    sort_order = Column(Integer, nullable=False, default=0)

    colourways = relationship(
        "ProductColourway",
        back_populates="product",
        cascade="all, delete-orphan",
        order_by="(ProductColourway.sort_order, ProductColourway.created_at)",
    )

    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="ck_products_slug_format"),
    )


class ProductColourway(BaseModel):
    __tablename__ = "product_colourways"

    product_id = Column(String, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    slug = Column(String(64), nullable=False)
    label = Column(String(64), nullable=False)
    hex_code = Column(String(7), nullable=True)
    available = Column(Boolean, nullable=False, default=True)
    sort_order = Column(Integer, nullable=False, default=0)

    # The garment picture sent to Clothsy. Stored on Cloudinary.
    garment_image_url = Column(String, nullable=True)
    garment_image_public_id = Column(String, nullable=True)
    garment_image_version = Column(String, nullable=True)

    product = relationship("Product", back_populates="colourways")

    __table_args__ = (
        UniqueConstraint("product_id", "slug", name="uq_colourway_product_slug"),
        CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="ck_colourways_slug_format"),
    )

    @property
    def variant_id(self) -> str:
        return f"{self.product.slug}.{self.slug}"
