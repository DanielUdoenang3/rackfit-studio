"""
Customer Profile Router: details, saved measurements and saved pieces.

Registered in main.py with prefix /api/v1 -> /api/v1/me
"""
from fastapi import APIRouter

from app.api.controller.customer.profile import (
    clear_saved_controller, delete_measurements_controller, get_measurements_controller, get_profile_controller,
    list_saved_controller, remove_saved_controller, save_measurements_controller, save_piece_controller,
    sync_saved_controller, update_profile_controller,
)
from app.schema.replies import MeasurementsReply

customer_profile_router = APIRouter(prefix="/me", tags=["Customer Profile"])

customer_profile_router.add_api_route(
    "", endpoint=get_profile_controller, methods=["GET"],
    summary="Who is signed in", description="The customer's details, or `401 SIGN_IN_REQUIRED`.",
)
customer_profile_router.add_api_route(
    "", endpoint=update_profile_controller, methods=["PATCH"],
    summary="Update my details",
    description="Any of `name`, `display_name` (shown beside published designs), `phone`, `default_address`.",
)

# ─── MEASUREMENTS ───────────────────────────────────────────────────────────────

customer_profile_router.add_api_route(
    "/measurements", endpoint=get_measurements_controller, methods=["GET"],
    response_model=MeasurementsReply, response_model_exclude_unset=True,
    summary="My saved measurements", description="`data.measurements` is `null` when nothing is saved.",
)
customer_profile_router.add_api_route(
    "/measurements", endpoint=save_measurements_controller, methods=["PUT"],
    response_model=MeasurementsReply, response_model_exclude_unset=True,
    summary="Save my measurements",
    description="""
Saves the whole set, replacing the last one. Lengths are always **centimetres**, whatever `unit` says.

- `preset`: `man` or `woman`. `volume`: the body volume slider, 0 to 100 (optional).
- `chest`, `waist`, `hip`, `shoulder`.
- `height`, `inseam` (cm), `foot_length`, `foot_width` (**mm**): optional. One that is not sent keeps its saved value; `null` clears it.
- `measured`: which of these were typed from a tape measure. Only these count as the shopper's own.
- `unit`: `cm` or `in`, for display. `skin_tone`: `tone-1` to `tone-6`.
""",
)
customer_profile_router.add_api_route(
    "/measurements", endpoint=delete_measurements_controller, methods=["DELETE"], summary="Delete my measurements",
)

# ─── SAVED PIECES ───────────────────────────────────────────────────────────────

customer_profile_router.add_api_route(
    "/saved", endpoint=list_saved_controller, methods=["GET"], summary="My saved pieces", description="Newest first.",
)
customer_profile_router.add_api_route(
    "/saved", endpoint=save_piece_controller, methods=["POST"],
    summary="Save a piece",
    description="**Body:** `product_id`, `colour_id`, `size_id`. One entry per piece and colour: another size replaces it.",
)
customer_profile_router.add_api_route(
    "/saved/sync", endpoint=sync_saved_controller, methods=["POST"],
    summary="Bring in pieces saved before signing in",
    description="**Body:** `{\"items\": [...]}`. Call once after sign-in. Never replaces what the account already has.",
)
customer_profile_router.add_api_route(
    "/saved", endpoint=clear_saved_controller, methods=["DELETE"], summary="Remove all saved pieces",
)
customer_profile_router.add_api_route(
    "/saved/{product_id}/{colour_id}", endpoint=remove_saved_controller, methods=["DELETE"], summary="Remove a saved piece",
)
