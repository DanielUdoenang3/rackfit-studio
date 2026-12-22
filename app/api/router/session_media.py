from fastapi import APIRouter

from app.api.controller.session_media import clear_session_media_controller

session_media_router = APIRouter(prefix="/session-media", tags=["Photo Try-on"])

session_media_router.add_api_route(
    "",
    endpoint=clear_session_media_controller,
    methods=["DELETE"],
    response_model=None,
    summary="Forget this session",
    description="""
Deletes every try-on of this browser's session and deletes the session cookie.

**Origin:** Must come from one of `PUBLIC_ORIGINS`, otherwise `403 FORBIDDEN`.

**Returns:** `200` with `data.cleared` = number of try-ons forgotten (`0` with no session).
A try-on that was still running is not given back to the daily limit.
""",
)
