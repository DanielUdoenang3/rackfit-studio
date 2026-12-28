from fastapi import APIRouter

from app.api.controller.product import get_product_controller, list_products_controller
from app.schema.replies import ProductReply, ProductsReply

product_router = APIRouter(prefix="/products", tags=["Products"])

product_router.add_api_route(
    "",
    endpoint=list_products_controller,
    methods=["GET"],
    response_model=ProductsReply,
    summary="List products",
    description="""
Active products for the shop, each in exactly the shape of the frontend's `productSchema`
(camelCase; optional fields are left out, never null), so `productSchema.parse()` accepts them.

Filter with `?category=tops|bottoms|shoes|accessories`. A colourway's variant id is
`<product id>.<colour id>`, which is what `POST /try-ons` expects; `photo: true` means photo
try-on is available in that colour. Cached for up to 5 minutes (admin changes clear it at once),
with an `ETag` for `304 Not Modified`.
""",
)

product_router.add_api_route(
    "/{product_id}",
    endpoint=get_product_controller,
    methods=["GET"],
    response_model=ProductReply,
    summary="Get one product",
    description="One active product by its id (slug), e.g. `halo-bomber`. `404` if missing or hidden. Cached for up to 5 minutes; admin changes clear it at once.",
)
