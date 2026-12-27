"""Products follow the frontend catalogue contract (src/domain/catalog/schema.ts).

Adds summary, material, stretch, price placeholder, hero/fresh flags, size specifications,
default and compare sizes, ease bands, asset and rights to products; hex/trim colours and a
display picture to colourways.

Existing products are converted safely and hidden (is_active = false) so an admin can review the
filled-in values before the shop serves them: old size labels become "estimated" size specs
without measurements, and unknown categories become "tops".

Revision ID: 0002_catalogue
Revises: 0001_initial
"""
import json
import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0002_catalogue"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CATEGORIES = ("tops", "bottoms", "shoes", "accessories")
ASSET_KIND = {"tops": "top", "bottoms": "trousers", "shoes": "shoe", "accessories": "bag"}


def _slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return value or "one-size"


def upgrade() -> None:
    # ── products: new columns (nullable first, filled, then tightened) ──
    op.add_column("products", sa.Column("summary", sa.Text(), nullable=True))
    op.add_column("products", sa.Column("material", sa.String(200), nullable=True))
    op.add_column("products", sa.Column("stretch", sa.String(8), nullable=True))
    op.alter_column("products", "price", new_column_name="price_amount")
    op.add_column("products", sa.Column("price_placeholder", sa.Boolean(), nullable=True))
    op.add_column("products", sa.Column("hero", sa.Boolean(), nullable=True))
    op.add_column("products", sa.Column("fresh", sa.Boolean(), nullable=True))
    op.add_column("products", sa.Column("default_size_id", sa.String(64), nullable=True))
    op.add_column("products", sa.Column("compare_size_ids", JSONB(), nullable=True))
    op.add_column("products", sa.Column("ease_bands", JSONB(), nullable=True))
    op.add_column("products", sa.Column("asset", JSONB(), nullable=True))
    op.add_column("products", sa.Column("rights", JSONB(), nullable=True))
    op.execute("ALTER TABLE products ALTER COLUMN modes TYPE JSONB USING modes::jsonb")
    op.execute("ALTER TABLE products ALTER COLUMN sizes TYPE JSONB USING sizes::jsonb")

    conn = op.get_bind()
    rows = conn.execute(sa.text(
        "SELECT id, name, description, category, price_amount, sizes, modes FROM products"
    )).mappings().all()
    for row in rows:
        category = row["category"] if row["category"] in CATEGORIES else "tops"
        labels = [s for s in (row["sizes"] or []) if isinstance(s, str)] or ["One size"]
        sizes, seen = [], set()
        for label in labels:
            size_id = _slug(label)
            if size_id in seen:
                continue
            seen.add(size_id)
            sizes.append({
                "id": size_id, "label": label[:32], "system": "one-size" if size_id == "one-size" else "alpha",
                "garment": {}, "footLengthMm": None, "provenance": "estimated", "available": True,
            })
        modes = [m for m in (row["modes"] or []) if m in ("rack", "avatar", "photo")]
        if category in ("shoes", "accessories"):
            modes = [m for m in modes if m != "photo"]
        conn.execute(
            sa.text("""
                UPDATE products SET
                    category = :category,
                    summary = :summary,
                    material = 'Not specified',
                    price_placeholder = (price_amount IS NULL),
                    price_amount = COALESCE(price_amount, 0),
                    hero = false, fresh = false,
                    modes = CAST(:modes AS jsonb),
                    sizes = CAST(:sizes AS jsonb),
                    default_size_id = :default_size,
                    ease_bands = '{}'::jsonb,
                    asset = CAST(:asset AS jsonb),
                    rights = CAST(:rights AS jsonb),
                    is_active = false
                WHERE id = :id
            """),
            {
                "id": row["id"],
                "category": category,
                "summary": (row["description"] or row["name"]).strip(),
                "modes": json.dumps(modes),
                "sizes": json.dumps(sizes),
                "default_size": sizes[0]["id"],
                "asset": json.dumps({"kind": ASSET_KIND[category], "finish": "jersey", "version": 1,
                                     "coversFootCm": 0, "fittedSizeIds": []}),
                "rights": json.dumps({"owner": "To be confirmed", "license": "To be confirmed"}),
            },
        )

    for column in ("summary", "material", "price_amount", "price_placeholder", "hero", "fresh",
                   "default_size_id", "ease_bands", "asset", "rights", "category"):
        op.alter_column("products", column, nullable=False)
    op.alter_column("products", "category", type_=sa.String(16), existing_nullable=False)
    op.drop_column("products", "description")
    op.create_check_constraint("ck_products_category", "products", "category IN ('tops', 'bottoms', 'shoes', 'accessories')")
    op.create_check_constraint("ck_products_stretch", "products", "stretch IS NULL OR stretch IN ('none', 'low', 'high')")
    op.create_check_constraint("ck_products_price", "products", "price_amount >= 0")

    # ── colourways ──
    op.alter_column("product_colourways", "hex_code", new_column_name="hex")
    op.add_column("product_colourways", sa.Column("trim_hex", sa.String(7), nullable=True))
    op.add_column("product_colourways", sa.Column("picture_url", sa.String(), nullable=True))
    op.add_column("product_colourways", sa.Column("picture_public_id", sa.String(), nullable=True))
    op.execute("UPDATE product_colourways SET hex = lower(COALESCE(hex, '#888888'))")
    op.execute("UPDATE product_colourways SET hex = '#888888' WHERE hex !~ '^#[0-9a-f]{6}$'")
    op.execute("UPDATE product_colourways SET trim_hex = hex")
    op.alter_column("product_colourways", "hex", nullable=False)
    op.alter_column("product_colourways", "trim_hex", nullable=False)
    op.create_check_constraint(
        "ck_colourways_hex", "product_colourways", "hex ~ '^#[0-9a-f]{6}$' AND trim_hex ~ '^#[0-9a-f]{6}$'"
    )


def downgrade() -> None:
    op.drop_constraint("ck_colourways_hex", "product_colourways", type_="check")
    op.drop_column("product_colourways", "picture_public_id")
    op.drop_column("product_colourways", "picture_url")
    op.drop_column("product_colourways", "trim_hex")
    op.alter_column("product_colourways", "hex", new_column_name="hex_code", nullable=True)

    op.drop_constraint("ck_products_price", "products", type_="check")
    op.drop_constraint("ck_products_stretch", "products", type_="check")
    op.drop_constraint("ck_products_category", "products", type_="check")
    op.add_column("products", sa.Column("description", sa.Text(), nullable=True))
    op.execute("UPDATE products SET description = summary")
    op.execute("""
        UPDATE products SET sizes = COALESCE(
            (SELECT jsonb_agg(s->>'label') FROM jsonb_array_elements(sizes) s), '[]'::jsonb)
    """)
    op.alter_column("products", "category", type_=sa.String(64), nullable=True)
    for column in ("rights", "asset", "ease_bands", "compare_size_ids", "default_size_id", "fresh", "hero",
                   "price_placeholder", "stretch", "material", "summary"):
        op.drop_column("products", column)
    op.alter_column("products", "price_amount", new_column_name="price", nullable=True)
    op.execute("ALTER TABLE products ALTER COLUMN sizes TYPE JSON USING sizes::json")
    op.execute("ALTER TABLE products ALTER COLUMN modes TYPE JSON USING modes::json")
