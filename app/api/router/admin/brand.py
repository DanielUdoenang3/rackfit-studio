"""
Admin Brand Router: brands and their size charts.

Registered in main.py with prefix /api/v1/admin -> /api/v1/admin/brands
"""
from fastapi import APIRouter

from app.api.controller.admin.brand import (
    create_brand_controller, delete_brand_controller, list_brands_controller, rename_brand_controller, set_chart_controller,
)
from app.schema.replies import AdminBrandsReply, BrandReply, Reply

admin_brand_router = APIRouter(prefix="/brands", tags=["Admin Brands"])

admin_brand_router.add_api_route(
    "", endpoint=list_brands_controller, methods=["GET"], response_model=AdminBrandsReply, response_model_exclude_unset=True,
    summary="All brands", description="For the list in the product form. `products` is how many pieces carry the brand.",
)
admin_brand_router.add_api_route(
    "", endpoint=create_brand_controller, methods=["POST"], status_code=201,
    response_model=BrandReply, response_model_exclude_unset=True,
    summary="Add a brand", description="**Body:** `id` (e.g. `rackfit`) and `name`. `409 BRAND_EXISTS` when the id is taken.",
)
admin_brand_router.add_api_route(
    "/{brand_id}", endpoint=rename_brand_controller, methods=["PATCH"], response_model=BrandReply, response_model_exclude_unset=True,
    summary="Rename a brand", description="**Body:** `name`. The id never changes.",
)
admin_brand_router.add_api_route(
    "/{brand_id}/sizes", endpoint=set_chart_controller, methods=["PUT"], response_model=BrandReply, response_model_exclude_unset=True,
    summary="Save a size chart",
    description="""
Replaces the whole chart of one `category` and `cut` (`woman`, `man` or `unisex`). Send sizes small to large.

Each size: `label`, `body` (`chest`, `waist`, `hip`, `shoulder`, `inseam` as `{min, max}` in cm) and, for shoes,
`footLengthMm` and `footWidthMm`. An empty `sizes` list removes the chart.
""",
)
admin_brand_router.add_api_route(
    "/{brand_id}", endpoint=delete_brand_controller, methods=["DELETE"], response_model=Reply, response_model_exclude_unset=True,
    summary="Delete a brand", description="`409 BRAND_IN_USE` while a product still has it.",
)
