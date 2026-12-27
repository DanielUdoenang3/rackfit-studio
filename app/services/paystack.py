"""
Paystack: starting a payment, checking one, and proving that a webhook is genuine.

Amounts go to and from Paystack in kobo (1 naira = 100 kobo). Everything else in this code is
in naira, so the conversion happens only here.
"""
import hashlib
import hmac
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional
from urllib.parse import quote

import httpx

from app.utils.settings import settings

log = logging.getLogger(__name__)


class PaystackError(Exception):
    """Paystack refused, or could not be reached. Nothing is known about the payment."""


@dataclass(frozen=True)
class PaymentLink:
    authorization_url: str
    access_code: str


@dataclass(frozen=True)
class PaymentResult:
    # success | failed | open (still being made) | unstarted (nothing was paid yet)
    state: str
    reference: str
    amount: Decimal
    currency: str
    paystack_id: Optional[int] = None
    channel: Optional[str] = None
    gateway_response: Optional[str] = None
    paid_at: Optional[datetime] = None


_STATES = {
    "success": "success", "failed": "failed", "reversed": "failed",
    "ongoing": "open", "pending": "open", "processing": "open", "queued": "open",
    "abandoned": "unstarted",
}

_http: Optional[httpx.AsyncClient] = None


def is_configured() -> bool:
    return bool(settings.PAYSTACK_SECRET_KEY)


def to_kobo(amount: Decimal) -> int:
    return int((Decimal(amount) * 100).to_integral_value())


def _client() -> httpx.AsyncClient:
    global _http
    if _http is None:
        _http = httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0), follow_redirects=False)
    return _http


async def close() -> None:
    global _http
    if _http is not None:
        await _http.aclose()
    _http = None


async def _call(method: str, path: str, **kwargs) -> httpx.Response:
    try:
        return await _client().request(
            method, f"{settings.PAYSTACK_BASE_URL.rstrip('/')}{path}",
            headers={"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}"}, **kwargs,
        )
    except httpx.HTTPError as error:
        log.warning("paystack did not answer: %s", type(error).__name__)
        raise PaystackError("Paystack did not answer.") from error


def _data(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError as error:
        raise PaystackError(f"Paystack answered {response.status_code} without JSON.") from error
    if response.status_code >= 400 or not body.get("status") or not isinstance(body.get("data"), dict):
        log.warning("paystack refused: %s %s", response.status_code, str(body.get("message"))[:120])
        raise PaystackError("Paystack refused the request.")
    return body["data"]


async def start(*, email: str, amount: Decimal, reference: str, metadata: dict) -> PaymentLink:
    data = _data(await _call("POST", "/transaction/initialize", json={
        "email": email,
        "amount": to_kobo(amount),
        "currency": "NGN",
        "reference": reference,
        "callback_url": settings.paystack_callback_url,
        "metadata": metadata,
    }))
    if not data.get("authorization_url"):
        raise PaystackError("Paystack sent no payment link.")
    return PaymentLink(data["authorization_url"], data.get("access_code") or "")


def read_result(data: dict) -> PaymentResult:
    """Reads a transaction, from the verify endpoint or a webhook."""
    paid_at = None
    if data.get("paid_at"):
        try:
            paid_at = datetime.fromisoformat(str(data["paid_at"]).replace("Z", "+00:00"))
        except ValueError:
            pass
    try:
        amount = Decimal(int(data.get("amount") or 0)) / 100
        paystack_id = int(data["id"]) if data.get("id") is not None else None
    except (TypeError, ValueError) as error:
        raise PaystackError("Paystack sent an unreadable payment.") from error
    return PaymentResult(
        # An unknown status is treated as still open: never as paid, never as failed.
        state=_STATES.get(str(data.get("status")).lower(), "open"),
        reference=str(data.get("reference") or ""),
        amount=amount,
        currency=str(data.get("currency") or ""),
        paystack_id=paystack_id,
        channel=(str(data["channel"])[:32] if data.get("channel") else None),
        gateway_response=(str(data["gateway_response"])[:200] if data.get("gateway_response") else None),
        paid_at=paid_at,
    )


async def check(reference: str) -> PaymentResult:
    response = await _call("GET", f"/transaction/verify/{quote(reference, safe='')}")
    if response.status_code == 404 or (response.status_code == 400 and "not found" in response.text.lower()):
        return PaymentResult("unstarted", reference, Decimal(0), "NGN")
    return read_result(_data(response))


def signature_is_valid(body: bytes, signature: Optional[str]) -> bool:
    """Paystack signs the raw body with our secret key (HMAC SHA-512)."""
    if not signature or not settings.PAYSTACK_SECRET_KEY:
        return False
    expected = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.strip().lower().encode())
