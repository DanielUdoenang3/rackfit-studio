"""
Signed, anonymous shopper sessions.

A session is a random number. It links a try-on to the browser that started it and says
nothing about the person. The cookie holds "<session_id>.<expires_ms>.<signature>".
"""
import base64
import hashlib
import hmac
import secrets
import time
from typing import Optional, Tuple

from fastapi import Request, Response

from app.utils.settings import settings

SESSION_SECONDS = 24 * 60 * 60


def cookie_name() -> str:
    # Browsers refuse a __Host- cookie unless it is also Secure, so only use it in production.
    return "__Host-rackfit" if settings.is_production else "rackfit"


def _sign(message: str) -> str:
    digest = hmac.new(settings.SESSION_SECRET.encode(), message.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def issue_session() -> Tuple[str, str]:
    """Returns (session_id, cookie value)."""
    session_id = secrets.token_urlsafe(18)
    expires = int((time.time() + SESSION_SECONDS) * 1000)
    token = f"{session_id}.{expires}.{_sign(f'session:{session_id}.{expires}')}"
    return session_id, token


def read_token(token: Optional[str]) -> Optional[str]:
    parts = (token or "").split(".")
    if len(parts) != 3:
        return None
    session_id, expires, signature = parts
    expected = _sign(f"session:{session_id}.{expires}")
    # Compare with compare_digest, never with ==
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        return None
    try:
        return session_id if int(expires) > time.time() * 1000 else None
    except ValueError:
        return None


def read_session_cookie(request: Request) -> Optional[str]:
    return read_token(request.cookies.get(cookie_name()))


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=cookie_name(),
        value=token,
        max_age=SESSION_SECONDS,
        path="/",
        secure=settings.is_production,
        httponly=True,
        samesite="strict",
    )


def delete_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=cookie_name(), path="/", secure=settings.is_production, httponly=True, samesite="strict"
    )
