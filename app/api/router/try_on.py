"""
Try-on Router

Photo try-on: the shopper's photo plus a garment, turned into a picture by Clothsy AI.
Registered in main.py with prefix /api/v1 -> /api/v1/try-ons
"""
from fastapi import APIRouter

from app.api.controller.try_on import get_try_on_controller, get_try_on_image_controller, start_try_on_controller

try_on_router = APIRouter(prefix="/try-ons", tags=["Photo Try-on"])


try_on_router.add_api_route(
    "",
    endpoint=start_try_on_controller,
    methods=["POST"],
    status_code=202,
    response_model=None,
    summary="Start a try-on",
    description="""
Start a photo try-on. Answers at once with a **pending** job; the browser then asks about it.

**Authentication:** A signed-in customer. Without one: `401 SESSION_REQUIRED`.

**Origin:** Must come from one of `PUBLIC_ORIGINS`, otherwise `403 FORBIDDEN`.

**Body (`multipart/form-data`):**
- `photo` (file): JPEG or PNG, up to 4 MB, at least 320 px on the short side.
- `previous_try_on_id` (string): instead of `photo`, uses the photo of one of your try-ons from
  the last 23 hours, so many pieces can be tried without uploading again. Send exactly one of the two.
- `variant_id` (string, required): product, a dot, then colour, e.g. `halo-bomber.lilac`.
  For a design from the lookbook: `design.<id>`.
- `idempotency_key` (string, required): 16 to 64 letters, digits, `_` or `-`. Repeating the
  same key returns the same job and never spends a second try.
- `adult`, `photo_rights` (string, required): the text `true`.
- `consent_version` (string, required): the text `2026-12-15`.

**Returns:** `202` with the job in `data`.

**Errors:** `SESSION_REQUIRED`, `INVALID_REQUEST`, `CONSENT_REQUIRED`, `UNSUPPORTED_IMAGE`, `IMAGE_TOO_LARGE`,
`IMAGE_TOO_SMALL`, `PRODUCT_UNAVAILABLE`, `FORBIDDEN`, `RATE_LIMITED`, `QUOTA_REACHED`,
`PROVIDER_*`, `PHOTO_REJECTED`, `GARMENT_REJECTED`.
""",
)

try_on_router.add_api_route(
    "/{job_id}",
    endpoint=get_try_on_controller,
    methods=["GET"],
    response_model=None,
    summary="Get a try-on",
    description="""
Ask how a try-on is going. Poll every 2.5 seconds while `status` is `pending`.

**Authentication:** A signed-in customer. Without one: `401 SESSION_REQUIRED`.
Someone else's job answers `404 NOT_FOUND`, exactly like one that never existed.

**Returns:** `200` with the job in `data`. A failed try-on is still a `200`: the request
worked, and the answer is that the try-on did not (see `data.failure`).
""",
)

try_on_router.add_api_route(
    "/{job_id}/image",
    endpoint=get_try_on_image_controller,
    methods=["GET"],
    response_model=None,
    summary="Get the finished picture",
    description="""
Loads the finished picture. **Returns image bytes, not JSON** (`image/jpeg`, `image/png` or
`image/webp`), streamed unchanged from Clothsy so its hidden "made with AI" label survives.

**Authentication:** A signed-in customer. The sign-in cookie makes this work in an `<img>` tag.

**Errors (JSON envelope):** `SESSION_REQUIRED`, `NOT_FOUND` (not ready, or not yours),
`EXPIRED` (older than 23 hours), `PROVIDER_UNAVAILABLE`.
""",
)
