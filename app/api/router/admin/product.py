"""
Admin Product Router

Product, colourway and garment picture management.
Registered in main.py with prefix /api/v1/admin -> /api/v1/admin/products
"""
from fastapi import APIRouter

from app.api.controller.admin.product import (
    add_colourway_controller, create_product_controller, delete_colourway_controller,
    delete_garment_image_controller, delete_product_controller, get_product_controller, list_products_controller,
    update_colourway_controller, update_product_controller, upload_garment_image_controller,
)

admin_product_router = APIRouter(prefix="/products", tags=["Admin Products"])

# ─── PRODUCTS ───────────────────────────────────────────────────────────────────

admin_product_router.add_api_route(
    "",
    endpoint=list_products_controller,
    methods=["GET"],
    summary="List products",
    description="All products, including hidden ones. Paginated; filter with `search` and `is_active`.",
)

admin_product_router.add_api_route(
    "",
    endpoint=create_product_controller,
    methods=["POST"],
    status_code=201,
    summary="Create a product",
    description="""
Create a product, optionally with its colourways.

- `id`: the product's public id (slug), e.g. `halo-bomber`. Lowercase letters, digits, dashes.
- `modes`: where it can be shown: any of `rack`, `avatar`, `photo`. Only products with
  `photo` can be tried on with a photo. Leave `photo` out for shoes and hats.
- Each colourway's `id` (e.g. `lilac`) makes the variant id `halo-bomber.lilac`.

Photo try-on starts working for a colourway once it has a garment picture
(`POST .../garment-image`).
""",
)

admin_product_router.add_api_route(
    "/{product_id}",
    endpoint=get_product_controller,
    methods=["GET"],
    summary="Get a product",
    description="`product_id` is the product's id (slug) or its `uuid`.",
)

admin_product_router.add_api_route(
    "/{product_id}",
    endpoint=update_product_controller,
    methods=["PATCH"],
    summary="Update a product",
    description="Send only the fields to change. Changing `id` changes every variant id of the product.",
)

admin_product_router.add_api_route(
    "/{product_id}",
    endpoint=delete_product_controller,
    methods=["DELETE"],
    summary="Delete a product",
    description="Deletes the product, its colourways and their garment pictures on Cloudinary.",
)

# ─── COLOURWAYS ─────────────────────────────────────────────────────────────────

admin_product_router.add_api_route(
    "/{product_id}/colourways",
    endpoint=add_colourway_controller,
    methods=["POST"],
    status_code=201,
    summary="Add a colourway",
    description="Add a colour to a product. `id` must be unique within the product.",
)

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}",
    endpoint=update_colourway_controller,
    methods=["PATCH"],
    summary="Update a colourway",
    description="Set `available: false` to stop photo try-on for this colour without deleting it.",
)

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}",
    endpoint=delete_colourway_controller,
    methods=["DELETE"],
    summary="Delete a colourway",
    description="Deletes the colourway and its garment picture.",
)

# ─── GARMENT PICTURES ───────────────────────────────────────────────────────────

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}/garment-image",
    endpoint=upload_garment_image_controller,
    methods=["POST"],
    summary="Upload the garment picture",
    description="""
Upload the picture Clothsy dresses the shopper in (`multipart/form-data`, field `file`).

- PNG, JPEG or WebP, up to 10 MB, at least 320 px on each side.
- Best: the garment alone, front view, transparent or plain background.
- Stored on Cloudinary as `<CLOUDINARY_FOLDER>/<variant_id>`. Uploading again replaces it.
""",
)

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}/garment-image",
    endpoint=delete_garment_image_controller,
    methods=["DELETE"],
    summary="Remove the garment picture",
    description="Photo try-on stops for this colourway until a new picture is uploaded.",
)
