"""
ASGI middleware.

BodyLimitMiddleware stops oversized uploads before they are parsed. Together with the larger
in-memory spool set in main.py, this means an uploaded photo is never written to disk (Rule 3).
"""
import json

from app.utils.failures import failure_envelope

TRY_ON_PATH = "/api/v1/try-ons"
TRY_ON_BODY_LIMIT = 4 * 1024 * 1024 + 256 * 1024     # 4 MB photo + the other form fields
DESIGN_PATH = "/api/v1/designs"
DESIGN_BODY_LIMIT = 20 * 1024 * 1024                 # Artwork data and up to three pictures
DEFAULT_BODY_LIMIT = 11 * 1024 * 1024                # Admin garment pictures (10 MB) + fields


def _limit_for(path: str) -> int:
    path = path.rstrip("/")
    if path == TRY_ON_PATH:
        return TRY_ON_BODY_LIMIT
    if path == DESIGN_PATH or path.startswith(f"{DESIGN_PATH}/"):
        return DESIGN_BODY_LIMIT
    return DEFAULT_BODY_LIMIT


class _TooLarge(Exception):
    pass


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)

        limit = _limit_for(scope.get("path", ""))
        is_try_on = limit == TRY_ON_BODY_LIMIT

        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    return await self._reject(send, is_try_on)
            except ValueError:
                return await self._reject(send, is_try_on)

        received = 0
        started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _TooLarge()
            return message

        async def tracking_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _TooLarge:
            if not started:
                await self._reject(send, is_try_on)

    @staticmethod
    async def _reject(send, is_try_on: bool):
        if is_try_on:
            body = failure_envelope("IMAGE_TOO_LARGE")
        else:
            body = {"status": "failure", "status_code": 413, "message": "The upload is too large.", "data": {}}
        payload = json.dumps(body).encode()
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"cache-control", b"no-store"),
                (b"content-length", str(len(payload)).encode()),
            ],
        })
        await send({"type": "http.response.body", "body": payload})
