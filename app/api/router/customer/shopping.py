"""
Shopping Routers: the cart, orders and payments.

Registered in main.py with prefix /api/v1 -> /api/v1/cart, /orders, /payments and /webhooks/paystack
"""
from fastapi import APIRouter

from app.api.controller.customer.shopping import (
    add_to_cart_controller, cancel_order_controller, clear_cart_controller, create_order_controller, get_cart_controller,
    get_order_controller, list_orders_controller, pay_order_controller, paystack_webhook_controller,
    remove_from_cart_controller, set_quantity_controller, verify_payment_controller,
)
from app.schema.replies import CartReply

cart_router = APIRouter(prefix="/cart", tags=["Cart"])
order_router = APIRouter(prefix="/orders", tags=["Orders"])
payment_router = APIRouter(tags=["Payments"])

# ─── CART ───────────────────────────────────────────────────────────────────────

cart_router.add_api_route(
    "", endpoint=get_cart_controller, methods=["GET"],
    response_model=CartReply, response_model_exclude_unset=True,
    summary="My cart",
    description="""
Every reply about the cart is the whole cart, with today's prices, stock, the delivery fee and the total.

A line that cannot be bought carries `problem` (`SOLD_OUT`, `NOT_ENOUGH`, `UNAVAILABLE`,
`NOT_PRICED`) and is not added up. `can_check_out` says whether the checkout button should work.
""",
)
cart_router.add_api_route(
    "/items", endpoint=add_to_cart_controller, methods=["POST"],
    response_model=CartReply, response_model_exclude_unset=True,
    summary="Add a piece",
    description="**Body:** `product_id`, `colour_id`, `size_id`, `quantity` (default 1). Adding the same piece again raises its quantity.",
)
cart_router.add_api_route(
    "/items/{item_id}", endpoint=set_quantity_controller, methods=["PATCH"],
    response_model=CartReply, response_model_exclude_unset=True, summary="Change the quantity",
)
cart_router.add_api_route(
    "/items/{item_id}", endpoint=remove_from_cart_controller, methods=["DELETE"],
    response_model=CartReply, response_model_exclude_unset=True, summary="Remove a piece",
)
cart_router.add_api_route("", endpoint=clear_cart_controller, methods=["DELETE"],
    response_model=CartReply, response_model_exclude_unset=True, summary="Empty the cart")

# ─── ORDERS ─────────────────────────────────────────────────────────────────────

order_router.add_api_route(
    "", endpoint=create_order_controller, methods=["POST"], status_code=201,
    summary="Check out",
    description="""
Turns the cart into an order (status `processing`), sets its stock aside and starts a Paystack
payment. Send the shopper to `data.payment.authorization_url`.

**Body:** `address` (`name`, `phone`, `street`, `city`, `state`), and optionally `note`,
`save_address`, `idempotency_key` (safe to repeat) and `expected_total` (refused if the price moved).

If `data.payment` is `null`, Paystack did not answer: the order exists, so offer `POST /orders/{id}/pay`.

**Errors:** `409` `CART_EMPTY`, `CART_CHANGED`, `SOLD_OUT`, `PRICE_CHANGED`; `503`
`CHECKOUT_CLOSED` (no delivery fee set) or `PAYMENTS_NOT_CONFIGURED`.
""",
)
order_router.add_api_route("", endpoint=list_orders_controller, methods=["GET"], summary="My orders", description="Newest first.")
order_router.add_api_route("/{order_id}", endpoint=get_order_controller, methods=["GET"], summary="One order")
order_router.add_api_route(
    "/{order_id}/pay", endpoint=pay_order_controller, methods=["POST"],
    summary="Pay for an unpaid order",
    description="Returns a payment page for a `processing` order. **Errors:** `409` `ALREADY_PAID` or `ORDER_CANCELLED`.",
)
order_router.add_api_route(
    "/{order_id}/cancel", endpoint=cancel_order_controller, methods=["POST"],
    summary="Cancel an unpaid order", description="Only while `processing`. The pieces go back on sale.",
)

# ─── PAYMENTS ───────────────────────────────────────────────────────────────────

payment_router.add_api_route(
    "/payments/verify", endpoint=verify_payment_controller, methods=["POST"],
    summary="Did the payment go through?",
    description="""
Call from the page Paystack returns to, with the `reference` from its address. We ask Paystack.

**Returns** `data.payment_status`: `success`, `failed` or `pending`, and the order.
""",
)
payment_router.add_api_route(
    "/webhooks/paystack", endpoint=paystack_webhook_controller, methods=["POST"],
    summary="Paystack webhook",
    description="For Paystack only. Put this address in the Paystack dashboard. Every call must carry a valid `x-paystack-signature`.",
)
