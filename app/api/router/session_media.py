from fastapi import APIRouter

from app.api.controller.session_media import clear_session_media_controller

session_media_router = APIRouter(prefix="/session-media", tags=["Photo Try-on"])

session_media_router.add_api_route(
    "",
    endpoint=clear_session_media_controller,
    methods=["DELETE"],
    response_model=None,
    summary="Remove my try-ons",
    description="""
Deletes every photo try-on of the signed-in customer. They stay signed in.

**Origin:** Must come from one of `PUBLIC_ORIGINS`, otherwise `403 FORBIDDEN`.

**Returns:** `200` with `data.cleared` = number of try-ons forgotten (`0` when there are none).
A try-on that was still running is not given back to the daily limit.
""",
)
