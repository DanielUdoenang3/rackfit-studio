"""
Admin Shop Router: settings, stock, orders, customers and community designs.

Registered in main.py with prefix /api/v1/admin
"""
from fastapi import APIRouter

from app.api.controller.admin.shop import (
    adjust_stock_controller, get_order_controller, get_settings_controller, get_stock_controller, list_customers_controller,
    list_designs_controller, list_orders_controller, low_stock_controller, record_refund_controller, review_design_controller,
    set_stock_controller, update_order_controller, update_settings_controller,
)
from app.schema.replies import (
    AdminDesignReply, AdminDesignsReply, AdminOrderReply, AdminOrdersReply, CustomersReply, LowStockReply,
)

admin_shop_router = APIRouter()

SETTINGS, STOCK, ORDERS, CUSTOMERS, DESIGNS = (
    ["Admin Settings"], ["Admin Stock"], ["Admin Orders"], ["Admin Customers"], ["Admin Designs"]
)

admin_shop_router.add_api_route(
    "/settings", endpoint=get_settings_controller, methods=["GET"], tags=SETTINGS,
    summary="Shop settings", description="Also says what is connected on this server (Paystack, email, pictures).",
)
admin_shop_router.add_api_route(
    "/settings", endpoint=update_settings_controller, methods=["PATCH"], tags=SETTINGS,
    summary="Change shop settings",
    description="""
- `delivery_fee`: the flat fee in naira. Checkout stays closed until it is set; `0` means free delivery.
- `designs_need_approval`: `true` holds published designs until an admin approves them.
- `design_report_limit`: how many people must report a design before it is hidden.
""",
)

admin_shop_router.add_api_route(
    "/stock/low", endpoint=low_stock_controller, methods=["GET"],
    response_model=LowStockReply, response_model_exclude_unset=True, tags=STOCK,
    summary="Running low", description="Every colour and size with `at_most` or fewer left, lowest first.",
)
admin_shop_router.add_api_route(
    "/products/{product_id}/stock", endpoint=get_stock_controller, methods=["GET"], tags=STOCK, summary="A product's stock",
)
admin_shop_router.add_api_route(
    "/products/{product_id}/stock", endpoint=set_stock_controller, methods=["PUT"], tags=STOCK,
    summary="Set stock",
    description="**Body:** `{\"items\": [{\"colour_id\", \"size_id\", \"quantity\"}]}`. Anything not listed is left alone.",
)
admin_shop_router.add_api_route(
    "/products/{product_id}/stock/adjust", endpoint=adjust_stock_controller, methods=["POST"], tags=STOCK,
    summary="Add or remove stock", description="`change` is added to what is there, so it is safe while people are buying.",
)

admin_shop_router.add_api_route(
    "/orders", endpoint=list_orders_controller, methods=["GET"],
    response_model=AdminOrdersReply, response_model_exclude_unset=True, tags=ORDERS,
    summary="All orders", description="Filter with `status`, `search` and `needs_attention`. `counts` has the total for each status.",
)
admin_shop_router.add_api_route("/orders/{order_id}", endpoint=get_order_controller, methods=["GET"],
    response_model=AdminOrderReply, response_model_exclude_unset=True, tags=ORDERS, summary="One order")
admin_shop_router.add_api_route(
    "/orders/{order_id}", endpoint=update_order_controller, methods=["PATCH"],
    response_model=AdminOrderReply, response_model_exclude_unset=True, tags=ORDERS,
    summary="Move an order along",
    description="""
`status`: `paid` to `shipped` to `delivered`, or `cancelled`. Only Paystack can mark an order `paid`.
The customer is emailed when it becomes `delivered`.

Cancelling puts the pieces back in stock unless the order was already shipped; `restock` overrides that.
""",
)
admin_shop_router.add_api_route(
    "/orders/{order_id}/refund", endpoint=record_refund_controller, methods=["POST"],
    response_model=AdminOrderReply, response_model_exclude_unset=True, tags=ORDERS,
    summary="Record a refund", description="Writes down a refund you already made in the Paystack dashboard. It moves no money.",
)

admin_shop_router.add_api_route(
    "/customers", endpoint=list_customers_controller, methods=["GET"],
    response_model=CustomersReply, response_model_exclude_unset=True, tags=CUSTOMERS, summary="Customers",
)

admin_shop_router.add_api_route(
    "/designs", endpoint=list_designs_controller, methods=["GET"],
    response_model=AdminDesignsReply, response_model_exclude_unset=True, tags=DESIGNS,
    summary="Community designs", description="Everything except drafts, with its reports. `reported=true` is the list to check.",
)
admin_shop_router.add_api_route(
    "/designs/{design_id}/review", endpoint=review_design_controller, methods=["POST"],
    response_model=AdminDesignReply, response_model_exclude_unset=True, tags=DESIGNS,
    summary="Publish or hide a design", description="**Body:** `action` (`publish` or `hide`) and a `reason` the designer sees.",
)
