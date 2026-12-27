"""
Design Routers: a customer's own tees (/designs) and the community lookbook (/lookbook).

Registered in main.py with prefix /api/v1
"""
from fastapi import APIRouter

from app.api.controller.designs import (
    create_design_controller, delete_design_controller, get_lookbook_design_controller, get_my_design_controller,
    like_design_controller, list_lookbook_controller, list_my_designs_controller, publish_design_controller,
    report_design_controller, unlike_design_controller, unpublish_design_controller, update_design_controller,
)

design_router = APIRouter(prefix="/designs", tags=["My Designs"])
lookbook_router = APIRouter(prefix="/lookbook", tags=["Community Lookbook"])

design_router.add_api_route(
    "", endpoint=create_design_controller, methods=["POST"], status_code=201,
    summary="Save a design",
    description="""
**Body (`multipart/form-data`):** `title`, and optionally `description`, `colour_id`, `publish`,
`artwork` (JSON file), `front`, `back` and `preview` (pictures).

Saved as a draft unless `publish` is `true`. Publishing needs a `preview` and a `front` or `back`.
""",
)
design_router.add_api_route(
    "", endpoint=list_my_designs_controller, methods=["GET"], summary="My designs", description="Drafts included. Without `artwork`.",
)
design_router.add_api_route(
    "/{design_id}", endpoint=get_my_design_controller, methods=["GET"],
    summary="One of my designs", description="Includes `artwork`, to open it in the designer again.",
)
design_router.add_api_route(
    "/{design_id}", endpoint=update_design_controller, methods=["PATCH"],
    summary="Change a design", description="Send only what changed, in the same form as saving.",
)
design_router.add_api_route("/{design_id}", endpoint=delete_design_controller, methods=["DELETE"], summary="Delete a design")
design_router.add_api_route(
    "/{design_id}/publish", endpoint=publish_design_controller, methods=["POST"],
    summary="Publish to the lookbook",
    description="Live at once. If an admin has turned approval on, `status` becomes `pending` instead.",
)
design_router.add_api_route(
    "/{design_id}/unpublish", endpoint=unpublish_design_controller, methods=["POST"], summary="Take out of the lookbook",
)

lookbook_router.add_api_route(
    "", endpoint=list_lookbook_controller, methods=["GET"],
    summary="Published designs",
    description="Open to everyone. `sort`: `newest` or `popular`. `liked` is about the signed-in customer.",
)
lookbook_router.add_api_route(
    "/{design_id}", endpoint=get_lookbook_design_controller, methods=["GET"],
    summary="One published design",
    description="""
Open to everyone. To try it on: print `front_url` and `back_url` on the 3D tee, or send
`variant_id` to `POST /try-ons` for the shopper's own photo.
""",
)
lookbook_router.add_api_route("/{design_id}/like", endpoint=like_design_controller, methods=["PUT"], summary="Like a design")
lookbook_router.add_api_route("/{design_id}/like", endpoint=unlike_design_controller, methods=["DELETE"], summary="Take back a like")
lookbook_router.add_api_route(
    "/{design_id}/report", endpoint=report_design_controller, methods=["POST"],
    summary="Report a design",
    description="**Body:** `reason` (`offensive`, `copied`, `spam`, `other`) and an optional `note`.",
)
