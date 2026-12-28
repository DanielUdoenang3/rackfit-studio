from fastapi import APIRouter

from app.api.controller.brand import get_brand_controller
from app.schema.replies import BrandReply

brand_router = APIRouter(prefix="/brands", tags=["Brands"])

brand_router.add_api_route(
    "/{brand_id}", endpoint=get_brand_controller, methods=["GET"], response_model=BrandReply,
    summary="A brand and its size charts",
    description="Which body the brand makes each size for. Sizes come small to large. Cached like products, with an `ETag`.",
)
