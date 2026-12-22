from fastapi import APIRouter

from app.api.controller.product import get_product_controller, list_products_controller

product_router = APIRouter(prefix="/products", tags=["Products"])

product_router.add_api_route(
    "",
    endpoint=list_products_controller,
    methods=["GET"],
    response_model=None,
    summary="List products",
    description="""
All active products with their colourways, for the shop frontend.

**Authentication:** None.

Each colourway carries its `variant_id` (`product.colour`), which is what
`POST /try-ons` expects. `photo_try_on` tells you whether to offer the camera for a product.
Cached for up to 5 minutes; admin changes clear the cache at once.
""",
)

product_router.add_api_route(
    "/{product_id}",
    endpoint=get_product_controller,
    methods=["GET"],
    response_model=None,
    summary="Get one product",
    description="One active product by its id (slug), e.g. `halo-bomber`. `404` if missing or hidden. Cached for up to 5 minutes; admin changes clear it at once.",
)
