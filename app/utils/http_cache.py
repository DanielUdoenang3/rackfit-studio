"""
HTTP caching for public, read-only replies (the product catalogue).

Adds an ETag and Cache-Control, and answers 304 Not Modified when the browser (or a CDN, or
Next.js) already has the same version, so unchanged data is not sent again.
Never use this for anything tied to a shopper or an admin.
"""
import hashlib
import json

from fastapi import Request, Response

PUBLIC_MAX_AGE = 60               # Browsers may reuse it for a minute without asking
STALE_WHILE_REVALIDATE = 300      # ...and show it for 5 more while checking in the background


def public_json(request: Request, body: dict, status_code: int = 200) -> Response:
    payload = json.dumps(body, separators=(",", ":"), default=str).encode()
    etag = f'W/"{hashlib.sha1(payload).hexdigest()[:20]}"'
    headers = {
        "ETag": etag,
        "Cache-Control": f"public, max-age={PUBLIC_MAX_AGE}, stale-while-revalidate={STALE_WHILE_REVALIDATE}",
    }
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    return Response(content=payload, status_code=status_code, media_type="application/json", headers=headers)
