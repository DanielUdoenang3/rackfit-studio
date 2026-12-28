"""
Admin Product Router

Products in the frontend's catalogue shape (src/domain/catalog/schema.ts), colourways, garment
and colour pictures, and bulk import.
Registered in main.py with prefix /api/v1/admin -> /api/v1/admin/products
"""
from fastapi import APIRouter

from app.api.controller.admin.product import (
    add_colourway_controller, create_product_controller, delete_colour_picture_controller,
    delete_colourway_controller, delete_garment_image_controller, delete_product_controller, get_product_controller,
    import_products_controller, list_products_controller, update_colourway_controller, update_product_controller,
    upload_colour_picture_controller, upload_garment_image_controller,
)
from app.schema.replies import AdminProductReply, AdminProductsReply

admin_product_router = APIRouter(prefix="/products", tags=["Admin Products"])

# ─── PRODUCTS ───────────────────────────────────────────────────────────────────

admin_product_router.add_api_route(
    "",
    endpoint=list_products_controller,
    response_model=AdminProductsReply,
    response_model_exclude_unset=True,
    methods=["GET"],
    summary="List products",
    description="All products, including hidden ones. Paginated; filter with `search`, `category` and `is_active`.",
)

admin_product_router.add_api_route(
    "",
    endpoint=create_product_controller,
    response_model=AdminProductReply,
    response_model_exclude_unset=True,
    methods=["POST"],
    status_code=201,
    summary="Create a product",
    description="""
Create a product with its colourways, in the frontend's catalogue shape (camelCase).

Checked against every catalogue rule: unique size and colour ids; `defaultSizeId`,
`compareSizeIds` and `asset.fittedSizeIds` must be sizes of this product; `fit` mode needs at
least one critical ease band; `photo` mode is refused for shoes and accessories.

Photo try-on starts for a colour once it has a garment picture
(`POST .../colourways/{colourway}/garment-image`).
""",
)

admin_product_router.add_api_route(
    "/import",
    endpoint=import_products_controller,
    methods=["POST"],
    summary="Import products",
    description="""
Create or replace up to 500 products in one go, e.g. the frontend's existing catalogue.
Body: `{"products": [<product>, ...]}`. Every product is checked before anything is saved.
Colourways are matched by id: existing ones keep their pictures.
""",
)

admin_product_router.add_api_route(
    "/{product_id}",
    endpoint=get_product_controller,
    response_model=AdminProductReply,
    response_model_exclude_unset=True,
    methods=["GET"],
    summary="Get a product",
    description="`product_id` is the product's id (e.g. `halo-bomber`) or its `uuid`.",
)

admin_product_router.add_api_route(
    "/{product_id}",
    endpoint=update_product_controller,
    response_model=AdminProductReply,
    response_model_exclude_unset=True,
    methods=["PATCH"],
    summary="Update a product",
    description="""
Send only the fields to change (camelCase). Lists and objects such as `sizes`, `easeBands`,
`asset` or `price` are replaced whole. The result must still pass every catalogue rule.
Changing `id` changes every variant id of the product.
""",
)

admin_product_router.add_api_route(
    "/{product_id}",
    endpoint=delete_product_controller,
    methods=["DELETE"],
    summary="Delete a product",
    description="Deletes the product, its colourways and their pictures on Cloudinary.",
)

# ─── COLOURWAYS ─────────────────────────────────────────────────────────────────

admin_product_router.add_api_route(
    "/{product_id}/colourways",
    endpoint=add_colourway_controller,
    methods=["POST"],
    status_code=201,
    summary="Add a colourway",
    description="Body: `id`, `label`, `hex`, `trimHex`, optional `available`, `sortOrder`.",
)

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}",
    endpoint=update_colourway_controller,
    methods=["PATCH"],
    summary="Update a colourway",
    description="Set `available: false` to stop selling a colour without deleting it.",
)

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}",
    endpoint=delete_colourway_controller,
    methods=["DELETE"],
    summary="Delete a colourway",
    description="Deletes the colourway and its pictures. A product keeps at least one colourway.",
)

# ─── PICTURES ───────────────────────────────────────────────────────────────────

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}/garment-image",
    endpoint=upload_garment_image_controller,
    methods=["POST"],
    summary="Upload the garment picture (photo try-on)",
    description="""
The picture Clothsy dresses the shopper in (`multipart/form-data`, field `file`). Uploading one
turns `photo` on for this colour. Best: the garment alone, front view, transparent or plain
background. Stored on Cloudinary as `<CLOUDINARY_FOLDER>/<variant_id>`.
""",
)

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}/garment-image",
    endpoint=delete_garment_image_controller,
    methods=["DELETE"],
    summary="Remove the garment picture",
    description="Turns `photo` off for this colour.",
)

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}/picture",
    endpoint=upload_colour_picture_controller,
    methods=["POST"],
    summary="Upload a colour picture (shop display)",
    description="For a colour without a rendered still. Served to the shop as the colourway's `picture`.",
)

admin_product_router.add_api_route(
    "/{product_id}/colourways/{colourway_id}/picture",
    endpoint=delete_colour_picture_controller,
    methods=["DELETE"],
    summary="Remove the colour picture",
    description="The colourway's `picture` is no longer sent.",
)
