"""
Clothsy AI client.

From the documentation at clothsyai.fabricvton.com/docs/api (guide, Appendix B):

| Call              | Send                                                     | Get back                         |
|-------------------|----------------------------------------------------------|----------------------------------|
| POST /images      | form field `file`, JPEG or PNG up to 4 MB. Free          | 201, id (img_...), expiresAt     |
| POST /tryons      | personImageId, garmentImageId, title, consent + Idempotency-Key | 202, id, status, pollUrl  |
| GET /tryons/{id}  | nothing                                                  | status (pending/success/failed), resultUrl |
| GET /account      | nothing. Free                                            | credits, scope                   |

Retries: 429, 500, 502, 503 and lost connections, three attempts in all, waiting one second
and then two, always with the same Idempotency-Key. If Clothsy asks us to wait more than five
seconds, stop and pass that wait on to the shopper. Nothing else is retried.

Rule 9: nothing from here (key, job number, link, error text) is ever sent to the browser.
"""
import asyncio
import logging
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

import httpx

from app.utils.failures import Failure

log = logging.getLogger(__name__)

CALL_TIMEOUT = httpx.Timeout(20.0)
RETRY_STATUSES = {429, 500, 502, 503}
RETRY_WAITS = (1.0, 2.0)
MAX_HONOURED_WAIT = 5
RESULT_TYPES = {"image/jpeg", "image/png", "image/webp"}

ERROR_MAP = {
    "PERSON_PHOTO_REJECTED": "PHOTO_REJECTED",
    "IMAGE_REJECTED": "PHOTO_REJECTED",
    "GARMENT_REJECTED": "GARMENT_REJECTED",
    "UNSUPPORTED_IMAGE": "UNSUPPORTED_IMAGE",
    "IMAGE_TOO_LARGE": "IMAGE_TOO_LARGE",
    "CONSENT_REQUIRED": "CONSENT_REQUIRED",
    "INSUFFICIENT_CREDITS": "PROVIDER_OUT_OF_CREDITS",
    "INVALID_API_KEY": "PROVIDER_NOT_CONFIGURED",
    "RATE_LIMITED": "RATE_LIMITED",
    "NOT_FOUND": "EXPIRED",
    "INVALID_IMAGE_ID": "INVALID_IMAGE_ID",  # Handled by the caller: upload again and retry once
    "START_FAILED": "PROVIDER_UNAVAILABLE",
    "MISSING_IDEMPOTENCY_KEY": "PROVIDER_UNAVAILABLE",
}
STATUS_MAP = {413: "IMAGE_TOO_LARGE", 402: "PROVIDER_OUT_OF_CREDITS", 401: "PROVIDER_NOT_CONFIGURED", 429: "RATE_LIMITED"}


class ImageIdExpired(Exception):
    """Clothsy no longer knows an uploaded image id (older than 24 hours)."""


@dataclass
class ProviderResult:
    status: str                      # pending | ready | failed
    result_url: Optional[str] = None
    failure_code: Optional[str] = None


def _their_code(body) -> Optional[str]:
    """Clothsy's errors look like {"error": "human text", "code": "PERSON_PHOTO_REJECTED"}."""
    if not isinstance(body, dict):
        return None
    if isinstance(body.get("code"), str):
        return body["code"]
    error = body.get("error")
    if isinstance(error, dict) and isinstance(error.get("code"), str):  # Older nested shape, just in case
        return error["code"]
    return None


def _their_reason(body) -> str:
    """Clothsy's code and explanation, on one short line for our log only. Shoppers never see it."""
    if not isinstance(body, dict):
        return "no reason given"
    text = body.get("error") or body.get("message")
    parts = [_their_code(body), text if isinstance(text, str) else None]
    return " ".join(": ".join(p for p in parts if p).split())[:200] or "no reason given"


def map_error(status_code: int, body) -> str:
    """Turns a Clothsy error into one of our codes (Appendix B)."""
    code = _their_code(body)
    if code in ERROR_MAP:
        return ERROR_MAP[code]
    return STATUS_MAP.get(status_code, "PROVIDER_UNAVAILABLE")


def _retry_after(response: httpx.Response) -> Optional[int]:
    value = response.headers.get("retry-after")
    try:
        return int(float(value)) if value else None
    except ValueError:
        return None


class ClothsyProvider:
    name = "clothsy"

    def __init__(self, api_key: str, base_url: str, client: Optional[httpx.AsyncClient] = None):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.AsyncClient(timeout=CALL_TIMEOUT, follow_redirects=False)

    async def close(self) -> None:
        await self.client.aclose()

    # ── Rule 8: fetch pictures only from Clothsy ───────────────────────────────
    def is_theirs(self, url: Optional[str]) -> bool:
        """Only ever fetch from Clothsy, whatever address a reply contains."""
        target = urlsplit(url or "")
        own_host = urlsplit(self.base_url).hostname or ""
        parent = own_host.split(".", 1)[1] if "." in own_host else own_host
        host = (target.hostname or "").lower()
        if target.scheme != "https" or not parent or target.username or target.password:
            return False
        return host == parent or host.endswith("." + parent)

    # ── Transport ──────────────────────────────────────────────────────────────
    async def _call(self, method: str, path: str, *, idempotency_key: Optional[str] = None, **kwargs) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        last_status = None
        for attempt in range(len(RETRY_WAITS) + 1):
            try:
                response = await self.client.request(method, f"{self.base_url}{path}", headers=headers, **kwargs)
            except httpx.TransportError:
                last_status = None
                log.warning("clothsy %s %s: connection failed (attempt %d)", method, path, attempt + 1)
            else:
                if response.status_code < 400:
                    try:
                        return response.json()
                    except ValueError:
                        raise Failure("PROVIDER_UNAVAILABLE")
                last_status = response.status_code
                try:
                    body = response.json()
                except ValueError:
                    body = None
                reason = _their_reason(body)
                if response.status_code not in RETRY_STATUSES:
                    code = map_error(response.status_code, body)
                    log.warning("clothsy %s %s: %s -> %s (%s)", method, path, response.status_code, code, reason)
                    if code == "INVALID_IMAGE_ID":
                        raise ImageIdExpired()
                    raise Failure(code)
                wait = _retry_after(response)
                if wait is not None and wait > MAX_HONOURED_WAIT:
                    raise Failure("RATE_LIMITED", retry_after_seconds=wait)
                log.warning("clothsy %s %s: %s (attempt %d, %s)", method, path, response.status_code, attempt + 1, reason)
            if attempt < len(RETRY_WAITS):
                await asyncio.sleep(RETRY_WAITS[attempt])

        raise Failure("RATE_LIMITED" if last_status == 429 else "PROVIDER_UNAVAILABLE")

    # ── Calls ──────────────────────────────────────────────────────────────────
    async def upload_image(self, data: bytes, filename: str = "image.jpg", content_type: str = "image/jpeg") -> str:
        body = await self._call("POST", "/images", files={"file": (filename, data, content_type)})
        image_id = body.get("id")
        if not image_id:
            raise Failure("PROVIDER_UNAVAILABLE")
        return image_id

    async def start(self, person_image_id: str, garment_image_id: str, title: str, idempotency_key: str) -> str:
        body = await self._call(
            "POST",
            "/tryons",
            idempotency_key=idempotency_key,
            json={
                "personImageId": person_image_id,
                "garmentImageId": garment_image_id,
                "title": title[:120],
                "consent": True,
            },
        )
        job_id = body.get("id")
        if not job_id:
            raise Failure("PROVIDER_UNAVAILABLE")
        return job_id

    async def check(self, provider_job_id: str) -> ProviderResult:
        body = await self._call("GET", f"/tryons/{provider_job_id}")
        status = body.get("status")
        if status == "success":
            url = body.get("resultUrl")
            if not self.is_theirs(url):  # Checked when received...
                log.error("clothsy job %s: result link is not on Clothsy's domain", provider_job_id)
                return ProviderResult("failed", failure_code="GENERATION_FAILED")
            return ProviderResult("ready", result_url=url)
        if status == "failed":
            code = map_error(200, body)
            if code in ("PROVIDER_UNAVAILABLE", "EXPIRED", "RATE_LIMITED"):
                code = "GENERATION_FAILED"
            return ProviderResult("failed", failure_code=code)
        return ProviderResult("pending")

    async def open_result(self, url: str) -> httpx.Response:
        """
        Opens the finished picture as a stream. The caller must close the response.
        No API key is sent, and redirects are never followed.
        """
        if not self.is_theirs(url):  # ...and checked again when opened
            raise Failure("PROVIDER_UNAVAILABLE")
        request = self.client.build_request("GET", url)
        try:
            response = await self.client.send(request, stream=True, follow_redirects=False)
        except httpx.TransportError:
            raise Failure("PROVIDER_UNAVAILABLE")
        if response.status_code != 200:
            await response.aclose()
            raise Failure("EXPIRED" if response.status_code in (403, 404, 410) else "PROVIDER_UNAVAILABLE")
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in RESULT_TYPES:
            await response.aclose()
            raise Failure("PROVIDER_UNAVAILABLE")
        return response

    async def account(self) -> dict:
        return await self._call("GET", "/account")
