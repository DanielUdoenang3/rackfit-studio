from fastapi import APIRouter

from app.api.controller.status import health_controller, photo_status_controller

status_router = APIRouter(tags=["Status"])

status_router.add_api_route(
    "/photo-status",
    endpoint=photo_status_controller,
    methods=["GET"],
    response_model=None,
    summary="Is photo try-on available?",
    description="""
Always `200`.

- `data.mode`: `live` (Clothsy connected), `simulated` (test pictures, labelled), or `off`
  (no key: hide the camera and point shoppers to the avatar).
- `data.remaining`: how many try-ons this visitor may still start today.
- `data.sign_in_required`: `true` when nobody is signed in. Photo try-on needs an account.
""",
)

status_router.add_api_route(
    "/health",
    endpoint=health_controller,
    methods=["GET"],
    response_model=None,
    summary="Health check",
    description="For uptime checks. `200` when the database and cache answer, `503` otherwise.",
)
